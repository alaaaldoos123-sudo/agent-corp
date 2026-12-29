"""Strict sandboxed workspace tools anchored inside a registered project root."""

from __future__ import annotations

import difflib
import os
import re
import tempfile
from pathlib import Path
from typing import Any

MAX_READ_BYTES = 128 * 1024
MAX_WRITE_BYTES = 256 * 1024
MAX_SEARCH_FILE_BYTES = 512 * 1024
MAX_LIST_ENTRIES = 200
MAX_SEARCH_RESULTS = 40

BLOCKED_DIRS: frozenset[str] = frozenset(
    {
        ".git",
        "node_modules",
        ".venv",
        "venv",
        "__pycache__",
        "dist",
        "build",
        ".worktrees",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
    }
)
BLOCKED_SUFFIXES: tuple[str, ...] = (".pem", ".key", ".db", ".sqlite", ".sqlite3", ".wal", ".shm")
BLOCKED_REL_SUBPATHS: tuple[tuple[str, ...], ...] = (
    ("data", "profiles"),
    ("data", "agentcorp.db"),
    ("data", ".agentcorp.key"),
)


class SandboxSecurityError(ValueError):
    """Raised whenever a tool attempts to access a path outside or blocked by the sandbox."""


def _is_blocked_relative_path(rel_parts: tuple[str, ...]) -> bool:
    if not rel_parts:
        return False

    lower_parts = tuple(part.lower() for part in rel_parts)
    if any(part in BLOCKED_DIRS for part in lower_parts):
        return True

    for blocked in BLOCKED_REL_SUBPATHS:
        if len(lower_parts) >= len(blocked) and lower_parts[: len(blocked)] == blocked:
            return True

    filename = lower_parts[-1]
    if filename == ".env" or (filename.startswith(".env.") and filename != ".env.example"):
        return True
    if any(filename.endswith(suffix) for suffix in BLOCKED_SUFFIXES):
        return True
    return False


def resolve_safe_path(root: Path, rel_path: str) -> Path:
    """Validate and resolve a path strictly inside `root`, blocking escapes and secrets."""
    if "\x00" in rel_path:
        raise SandboxSecurityError("Null byte detected in path.")

    root_resolved = root.resolve()
    raw = rel_path.strip() or "."
    candidate_input = Path(raw)

    if candidate_input.is_absolute():
        resolved_candidate = candidate_input.resolve(strict=False)
        if not resolved_candidate.is_relative_to(root_resolved):
            raise SandboxSecurityError(f"Absolute path '{raw}' is outside workspace root.")
        rel_parts = resolved_candidate.relative_to(root_resolved).parts
    else:
        if any(part == ".." for part in candidate_input.parts):
            raise SandboxSecurityError(f"Path traversal ('..') is not allowed: '{raw}'.")
        # Walk existing intermediate components to block symlink escapes before final resolve.
        cursor = root_resolved
        for part in candidate_input.parts:
            if part in ("", "."):
                continue
            cursor = cursor / part
            if cursor.is_symlink():
                target = cursor.resolve(strict=False)
                if not target.is_relative_to(root_resolved):
                    raise SandboxSecurityError(f"Symlink escape blocked for '{raw}'.")
        resolved_candidate = (root_resolved / candidate_input).resolve(strict=False)
        if not resolved_candidate.is_relative_to(root_resolved):
            raise SandboxSecurityError(f"Resolved path '{raw}' escapes workspace root.")
        rel_parts = resolved_candidate.relative_to(root_resolved).parts

    if _is_blocked_relative_path(rel_parts):
        raise SandboxSecurityError(f"Access to sensitive or ignored path '{raw}' is blocked.")

    return resolved_candidate


def _to_rel_posix(root: Path, target: Path) -> str:
    return target.resolve().relative_to(root.resolve()).as_posix() or "."


def tool_list_files(
    root: Path,
    path: str = ".",
    max_depth: int = 3,
    max_entries: int = MAX_LIST_ENTRIES,
) -> str:
    """Return a clean indented directory tree up to `max_depth` and `max_entries`."""
    target = resolve_safe_path(root, path)
    if not target.exists():
        return f"Directory not found: {path}"
    if not target.is_dir():
        return f"Not a directory: {path}"

    clamped_depth = max(1, min(6, int(max_depth)))
    entry_limit = max(1, min(MAX_LIST_ENTRIES, int(max_entries)))
    lines: list[str] = []
    truncated = False

    def _walk(current: Path, depth: int) -> None:
        nonlocal truncated
        if truncated or depth > clamped_depth:
            return
        try:
            entries = sorted(
                current.iterdir(),
                key=lambda item: (not item.is_dir(), item.name.lower()),
            )
        except OSError:
            return

        for entry in entries:
            if len(lines) >= entry_limit:
                truncated = True
                return
            try:
                rel_parts = entry.resolve(strict=False).relative_to(root.resolve()).parts
            except ValueError:
                continue
            if _is_blocked_relative_path(rel_parts):
                continue
            if entry.is_symlink():
                try:
                    if not entry.resolve(strict=False).is_relative_to(root.resolve()):
                        continue
                except OSError:
                    continue

            indent = "  " * (depth - 1)
            suffix = "/" if entry.is_dir() else ""
            lines.append(f"{indent}{entry.name}{suffix}")
            if entry.is_dir() and depth < clamped_depth and not entry.is_symlink():
                _walk(entry, depth + 1)

    _walk(target, 1)
    if not lines:
        return f"(empty directory: {path})"
    header = f"Files in {_to_rel_posix(root, target)} (max_depth={clamped_depth}):"
    if truncated:
        lines.append(f"... (truncated at {entry_limit} entries)")
    return "\n".join([header, *lines])


def tool_read_file(
    root: Path,
    path: str,
    start_line: int = 1,
    end_line: int = 200,
) -> str:
    """Read a numbered line slice of a text file inside the sandbox."""
    target = resolve_safe_path(root, path)
    if not target.exists():
        return f"File not found: {path}"
    if not target.is_file():
        return f"Path is not a file: {path}"

    raw_bytes = target.read_bytes()
    truncated_notice = ""
    if len(raw_bytes) > MAX_READ_BYTES:
        raw_bytes = raw_bytes[:MAX_READ_BYTES]
        truncated_notice = f"\n... [truncated at {MAX_READ_BYTES // 1024} KB]"

    if b"\x00" in raw_bytes[:4096]:
        return f"Binary file skipped: {path}"

    text = raw_bytes.decode("utf-8", errors="replace")
    all_lines = text.splitlines()
    total_lines = len(all_lines)
    if total_lines == 0:
        return f"{_to_rel_posix(root, target)} (0 lines — empty file)"

    start = max(1, int(start_line))
    end = max(start, min(total_lines, int(end_line)))
    sliced = [
        f"{idx:>4}: {all_lines[idx - 1]}"
        for idx in range(start, end + 1)
    ]
    header = f"{_to_rel_posix(root, target)} (lines {start}-{end} of {total_lines})"
    return header + "\n" + "\n".join(sliced) + truncated_notice


def tool_search_code(
    root: Path,
    query: str,
    path: str = ".",
    max_results: int = MAX_SEARCH_RESULTS,
) -> str:
    """Safe regex/literal search across text files inside the sandbox."""
    cleaned_query = query.strip()
    if not cleaned_query:
        return "Search query cannot be empty."

    target = resolve_safe_path(root, path)
    if not target.exists():
        return f"Search path not found: {path}"

    limit = max(1, min(MAX_SEARCH_RESULTS, int(max_results)))
    try:
        pattern = re.compile(cleaned_query, re.IGNORECASE)
    except re.error:
        pattern = re.compile(re.escape(cleaned_query), re.IGNORECASE)

    root_resolved = root.resolve()
    matches: list[str] = []

    def _scan_file(file_path: Path) -> None:
        if len(matches) >= limit:
            return
        try:
            if file_path.stat().st_size > MAX_SEARCH_FILE_BYTES:
                return
            raw = file_path.read_bytes()
        except OSError:
            return
        if b"\x00" in raw[:4096]:
            return
        rel = file_path.resolve(strict=False).relative_to(root_resolved).as_posix()
        for line_no, line in enumerate(raw.decode("utf-8", errors="replace").splitlines(), start=1):
            if pattern.search(line):
                snippet = line.strip()[:180]
                matches.append(f"{rel}:{line_no}: {snippet}")
                if len(matches) >= limit:
                    return

    if target.is_file():
        _scan_file(target)
    else:
        for dirpath, dirnames, filenames in os.walk(target):
            current = Path(dirpath)
            # Prune blocked directories in-place so os.walk never enters them.
            dirnames[:] = sorted(
                d
                for d in dirnames
                if not _is_blocked_relative_path(
                    (current / d).resolve(strict=False).relative_to(root_resolved).parts
                )
                and not (current / d).is_symlink()
            )
            for fname in sorted(filenames):
                if len(matches) >= limit:
                    break
                candidate = current / fname
                if candidate.is_symlink():
                    continue
                rel_parts = candidate.resolve(strict=False).relative_to(root_resolved).parts
                if _is_blocked_relative_path(rel_parts):
                    continue
                _scan_file(candidate)
            if len(matches) >= limit:
                break

    if not matches:
        return f"No matches found for '{cleaned_query}'."
    suffix = f"\n... (capped at {limit} results)" if len(matches) >= limit else ""
    return f"Found {len(matches)} match(es) for '{cleaned_query}':\n" + "\n".join(matches) + suffix


def build_file_change_proposal(
    root: Path,
    path: str,
    content: str,
    summary: str,
) -> dict[str, Any]:
    """Validate path/size and generate a unified diff WITHOUT writing to disk."""
    encoded = content.encode("utf-8")
    if len(encoded) > MAX_WRITE_BYTES:
        raise SandboxSecurityError(
            f"Proposed content exceeds {MAX_WRITE_BYTES // 1024} KB limit."
        )

    target = resolve_safe_path(root, path)
    rel_posix = target.relative_to(root.resolve()).as_posix()

    if target.exists() and target.is_dir():
        raise SandboxSecurityError(f"Cannot propose file change on directory '{rel_posix}'.")

    if target.exists():
        action = "modify"
        original_text = target.read_text(encoding="utf-8", errors="replace")
        from_file = f"a/{rel_posix}"
    else:
        action = "create"
        original_text = ""
        from_file = "/dev/null"

    diff_lines = list(
        difflib.unified_diff(
            original_text.splitlines(keepends=True),
            content.splitlines(keepends=True),
            fromfile=from_file,
            tofile=f"b/{rel_posix}",
            lineterm="\n",
        )
    )
    unified_diff = "".join(diff_lines)
    if not unified_diff:
        unified_diff = f"--- {from_file}\n+++ b/{rel_posix}\n(no textual changes)\n"

    return {
        "relative_path": rel_posix,
        "action": action,
        "summary": summary.strip()[:500] or f"{action.title()} {rel_posix}",
        "proposed_content": content,
        "unified_diff": unified_diff,
    }


def _assert_no_escaping_symlink_components(root_resolved: Path, candidate: Path) -> None:
    """Re-verify every existing path component stays inside `root_resolved` (TOCTOU guard)."""
    rel = candidate.relative_to(root_resolved)
    cursor = root_resolved
    for part in rel.parts:
        cursor = cursor / part
        if cursor.is_symlink():
            resolved = cursor.resolve(strict=False)
            if not resolved.is_relative_to(root_resolved):
                raise SandboxSecurityError(f"Symlink escape blocked for '{rel.as_posix()}'.")


def apply_proposal_to_disk(root: Path, relative_path: str, proposed_content: str) -> Path:
    """Re-validate sandbox and atomically write an approved FileChangeProposal to disk."""
    encoded = proposed_content.encode("utf-8")
    if len(encoded) > MAX_WRITE_BYTES:
        raise SandboxSecurityError(
            f"Proposed content exceeds {MAX_WRITE_BYTES // 1024} KB limit."
        )

    root_resolved = root.resolve()
    target = resolve_safe_path(root_resolved, relative_path)
    _assert_no_escaping_symlink_components(root_resolved, target.parent)
    if target.is_symlink():
        raise SandboxSecurityError(f"Refusing to write through symlink '{relative_path}'.")

    target.parent.mkdir(parents=True, exist_ok=True)
    # Re-check immediately before temp file creation and atomic os.replace.
    _assert_no_escaping_symlink_components(root_resolved, target.parent)
    resolved_parent = target.parent.resolve()
    if not resolved_parent.is_relative_to(root_resolved):
        raise SandboxSecurityError(f"Parent directory escapes workspace root: '{relative_path}'.")
    final_target = resolved_parent / target.name
    if final_target.is_symlink():
        raise SandboxSecurityError(f"Refusing to replace symlink '{relative_path}'.")

    fd, tmp_name = tempfile.mkstemp(dir=str(resolved_parent), prefix=".agentcorp_tmp_")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(encoded)
        _assert_no_escaping_symlink_components(root_resolved, final_target)
        os.replace(tmp_name, final_target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise
    return final_target
