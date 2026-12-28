import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  type AccountIdentityRead,
  type CLIStatusRead,
  type LoginSessionRead,
  type ServiceName,
  cancelLoginSession,
  confirmLoginSession,
  fetchLoginSession,
  sendLoginSessionInput,
  startIdentityLogin,
} from "../lib/api";

interface LoginSessionModalProps {
  identity: AccountIdentityRead;
  service: ServiceName;
  cliStatus?: CLIStatusRead;
  onClose: () => void;
  onAuthenticated: () => Promise<void>;
}

const SERVICE_TITLES: Record<ServiceName, string> = {
  antigravity: "Antigravity (agy)",
  codex: "Codex (codex)",
  copilot: "Copilot (copilot)",
};

function splitCommand(raw: string): string[] {
  return raw
    .trim()
    .split(/\s+/)
    .filter(Boolean);
}

export default function LoginSessionModal({
  identity,
  service,
  cliStatus,
  onClose,
  onAuthenticated,
}: LoginSessionModalProps) {
  const [loginCmd, setLoginCmd] = useState(
    (cliStatus?.default_login_cmd ?? [service]).join(" ")
  );
  const [completionCmd, setCompletionCmd] = useState(
    (cliStatus?.default_run_cmd ?? [service, "-p"]).join(" ")
  );
  const [promptMode, setPromptMode] = useState<"arg" | "stdin">(
    cliStatus?.default_prompt_mode ?? "arg"
  );
  const [showAdvanced, setShowAdvanced] = useState(false);

  const [session, setSession] = useState<LoginSessionRead | null>(null);
  const [starting, setStarting] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [inputText, setInputText] = useState("");
  const [copiedCode, setCopiedCode] = useState(false);
  const notifiedAuthRef = useRef(false);
  const outputRef = useRef<HTMLPreElement | null>(null);

  const isTerminalState =
    session?.status === "authenticated" ||
    session?.status === "failed" ||
    session?.status === "cancelled";

  useEffect(() => {
    if (!session || isTerminalState) return;
    let cancelled = false;

    const timer = window.setInterval(async () => {
      try {
        const next = await fetchLoginSession(session.session_id);
        if (cancelled) return;
        setSession(next);
        if (next.status === "authenticated" && !notifiedAuthRef.current) {
          notifiedAuthRef.current = true;
          await onAuthenticated();
        }
      } catch (err) {
        if (!cancelled) {
          setError(err instanceof Error ? err.message : "Failed to poll login session.");
        }
      }
    }, 800);

    return () => {
      cancelled = true;
      window.clearInterval(timer);
    };
  }, [session, isTerminalState, onAuthenticated]);

  const lastOutputLine = session?.output_lines[session.output_lines.length - 1];
  useEffect(() => {
    if (outputRef.current) {
      outputRef.current.scrollTop = outputRef.current.scrollHeight;
    }
  }, [session?.output_lines.length, lastOutputLine]);

  const handleStart = async () => {
    setError(null);
    setStarting(true);
    notifiedAuthRef.current = false;
    try {
      const parsedLogin = splitCommand(loginCmd);
      const parsedCompletion = splitCommand(completionCmd);
      if (parsedLogin.length === 0) {
        throw new Error("Login command cannot be empty.");
      }
      const created = await startIdentityLogin(identity.id, service, {
        login_command: parsedLogin,
        completion_command: parsedCompletion.length > 0 ? parsedCompletion : undefined,
        prompt_mode: promptMode,
      });
      setSession(created);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to start login session.");
    } finally {
      setStarting(false);
    }
  };

  const handleSendInput = async (event?: FormEvent, overrideText?: string) => {
    event?.preventDefault();
    if (!session) return;
    setError(null);
    setSubmitting(true);
    try {
      const textToSend = overrideText !== undefined ? overrideText : inputText;
      const updated = await sendLoginSessionInput(session.session_id, textToSend, true);
      setSession(updated);
      if (overrideText === undefined) setInputText("");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to send input to CLI.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleConfirm = async () => {
    if (!session) return;
    setError(null);
    setSubmitting(true);
    try {
      const updated = await confirmLoginSession(session.session_id);
      setSession(updated);
      if (!notifiedAuthRef.current) {
        notifiedAuthRef.current = true;
        await onAuthenticated();
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to confirm login.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleCancel = async () => {
    if (!session || isTerminalState) {
      onClose();
      return;
    }
    setSubmitting(true);
    try {
      await cancelLoginSession(session.session_id);
    } catch {
      // ignore if already stopped
    } finally {
      setSubmitting(false);
      onClose();
    }
  };

  const handleCopyCode = async () => {
    if (!session?.device_code) return;
    try {
      await navigator.clipboard.writeText(session.device_code);
      setCopiedCode(true);
      window.setTimeout(() => setCopiedCode(false), 1800);
    } catch {
      setCopiedCode(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="login-modal-title"
      className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
    >
      <div className="max-h-[92vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
        <div className="flex items-start justify-between gap-4 border-b border-slate-800 pb-4">
          <div>
            <h3 id="login-modal-title" className="text-base font-semibold text-white">
              Connect {SERVICE_TITLES[service]} — {identity.label}
            </h3>
            <p className="mt-0.5 text-xs text-slate-400">
              Isolated profile: <code className="text-slate-300">{identity.slug}</code>
              {identity.email ? ` · ${identity.email}` : ""}
            </p>
          </div>
          <button
            type="button"
            onClick={() => void handleCancel()}
            className="text-xs font-medium text-slate-400 hover:text-white"
          >
            Close
          </button>
        </div>

        <div className="mt-5 space-y-4">
          {error && (
            <div
              role="alert"
              className="rounded-xl border border-rose-500/30 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200"
            >
              {error}
            </div>
          )}

          {!session ? (
            <div className="space-y-4">
              {cliStatus && !cliStatus.installed && (
                <div className="rounded-xl border border-amber-500/30 bg-amber-950/30 p-3.5 text-xs text-amber-200">
                  <p className="font-medium">
                    {cliStatus.display_name} was not detected on your WSL PATH.
                  </p>
                  <p className="mt-1 text-amber-100/80">Install it in WSL with:</p>
                  <code className="mt-1.5 block rounded bg-slate-950 px-2.5 py-1.5 font-mono text-[11px] text-amber-200">
                    {cliStatus.install_hint}
                  </code>
                </div>
              )}

              <p className="text-sm text-slate-300">
                AgentCorp will launch the login CLI inside an isolated PTY for{" "}
                <strong className="text-white">{identity.label}</strong> with{" "}
                <code className="rounded bg-slate-950 px-1.5 py-0.5 text-xs text-indigo-300">
                  BROWSER=echo
                </code>{" "}
                so OAuth links and device codes appear right here.
              </p>

              <div className="rounded-xl border border-slate-800 bg-slate-950/70 px-3.5 py-2.5 text-xs">
                <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  Command to execute
                </p>
                <code className="mt-1 block break-all font-mono text-indigo-200">
                  {loginCmd.trim() || service}
                </code>
              </div>

              <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
                <button
                  type="button"
                  onClick={() => setShowAdvanced((prev) => !prev)}
                  className="flex w-full items-center justify-between text-xs font-medium text-slate-300 hover:text-white"
                >
                  <span>Advanced CLI Commands</span>
                  <span className="text-slate-500">{showAdvanced ? "Hide" : "Edit"}</span>
                </button>
                {showAdvanced && (
                  <div className="mt-3 space-y-3 border-t border-slate-800 pt-3">
                    <label className="block space-y-1 text-xs">
                      <span className="text-slate-400">Login Command</span>
                      <input
                        type="text"
                        value={loginCmd}
                        onChange={(e) => setLoginCmd(e.target.value)}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block space-y-1 text-xs">
                      <span className="text-slate-400">Completion Command</span>
                      <input
                        type="text"
                        value={completionCmd}
                        onChange={(e) => setCompletionCmd(e.target.value)}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block space-y-1 text-xs">
                      <span className="text-slate-400">Prompt Mode</span>
                      <select
                        value={promptMode}
                        onChange={(e) => setPromptMode(e.target.value as "arg" | "stdin")}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 text-xs text-white focus:border-indigo-500 focus:outline-none"
                      >
                        <option value="arg">arg (append prompt to argv)</option>
                        <option value="stdin">stdin (pipe prompt to stdin)</option>
                      </select>
                    </label>
                  </div>
                )}
              </div>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={onClose}
                  className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  disabled={starting}
                  onClick={() => void handleStart()}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {starting ? "Starting PTY…" : "Start Interactive Login"}
                </button>
              </div>
            </div>
          ) : (
            <div className="space-y-4">
              <div className="flex flex-wrap items-center justify-between gap-2 rounded-xl border border-slate-800 bg-slate-950/70 px-4 py-2.5 text-xs">
                <span className="text-slate-400">
                  Status:{" "}
                  <strong
                    className={
                      session.status === "authenticated"
                        ? "text-emerald-300"
                        : session.status === "failed"
                          ? "text-rose-300"
                          : session.status === "cancelled"
                            ? "text-slate-400"
                            : "text-amber-300"
                    }
                  >
                    {session.status}
                  </strong>
                </span>
                <code className="text-[11px] text-slate-500">
                  {session.login_command.join(" ")}
                </code>
              </div>

              {session.auth_url && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-500/40 bg-indigo-500/10 p-4">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-semibold text-indigo-200">
                      Login URL Detected
                    </p>
                    <p className="mt-0.5 truncate font-mono text-[11px] text-indigo-100/80">
                      {session.auth_url}
                    </p>
                  </div>
                  <a
                    href={session.auth_url}
                    target="_blank"
                    rel="noopener noreferrer"
                    className="shrink-0 rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
                  >
                    Open Login Link ↗
                  </a>
                </div>
              )}

              {session.device_code && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-emerald-500/30 bg-emerald-500/10 p-4">
                  <div>
                    <p className="text-xs font-medium text-emerald-200">Device Code</p>
                    <p className="mt-1 font-mono text-2xl font-bold tracking-widest text-white">
                      {session.device_code}
                    </p>
                  </div>
                  <button
                    type="button"
                    onClick={() => void handleCopyCode()}
                    className="rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white hover:bg-emerald-500"
                  >
                    {copiedCode ? "Copied!" : "Copy Code"}
                  </button>
                </div>
              )}

              {session.status === "authenticated" && (
                <div className="rounded-xl border border-emerald-500/40 bg-emerald-950/40 p-3.5 text-xs text-emerald-200">
                  Connected and activated! Account linked to{" "}
                  <code className="text-white">
                    {cliStatus?.default_pool ?? `${service}-pool`}
                  </code>{" "}
                  and <code className="text-white">default</code>.
                </div>
              )}

              {session.status === "failed" && session.error_message && (
                <div className="rounded-xl border border-rose-500/40 bg-rose-950/40 p-3.5 text-xs text-rose-200">
                  {session.error_message}
                </div>
              )}

              <div>
                <p className="mb-1.5 text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                  Live CLI Output
                </p>
                <pre
                  ref={outputRef}
                  className="max-h-56 min-h-[120px] overflow-y-auto whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed text-slate-300"
                >
                  {session.output_lines.length > 0
                    ? session.output_lines.join("\n")
                    : "Waiting for CLI output…"}
                </pre>
              </div>

              {!isTerminalState && (
                <form
                  onSubmit={(e) => void handleSendInput(e)}
                  className="flex flex-wrap gap-2"
                >
                  <input
                    type="text"
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                    placeholder="Paste verification code / send input to CLI…"
                    className="min-w-[200px] flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                  />
                  <button
                    type="submit"
                    disabled={submitting}
                    className="rounded-lg bg-slate-800 px-3.5 py-2 text-xs font-medium text-white ring-1 ring-inset ring-slate-700 hover:bg-slate-700 disabled:opacity-50"
                  >
                    Send
                  </button>
                  <button
                    type="button"
                    disabled={submitting}
                    onClick={() => void handleSendInput(undefined, "")}
                    className="rounded-lg bg-slate-800 px-3 py-2 text-xs font-medium text-slate-300 ring-1 ring-inset ring-slate-700 hover:bg-slate-700 disabled:opacity-50"
                  >
                    Send Enter
                  </button>
                </form>
              )}

              <div className="flex flex-wrap items-center justify-end gap-2 border-t border-slate-800 pt-4">
                {!isTerminalState ? (
                  <>
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => void handleCancel()}
                      className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                    >
                      Cancel
                    </button>
                    <button
                      type="button"
                      disabled={submitting}
                      onClick={() => void handleConfirm()}
                      className="rounded-lg bg-emerald-600 px-4 py-2 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                    >
                      I Completed Login (Activate Account)
                    </button>
                  </>
                ) : (
                  <button
                    type="button"
                    onClick={onClose}
                    className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500"
                  >
                    Done
                  </button>
                )}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
