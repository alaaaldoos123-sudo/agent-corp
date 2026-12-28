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
  onOpenNetworkSettings: () => void;
}

const SERVICE_TITLES: Record<ServiceName, string> = {
  antigravity: "Antigravity (agy)",
  codex: "Codex (codex)",
  copilot: "Copilot (copilot)",
};

const SERVICE_STEPS: Record<ServiceName, string[]> = {
  antigravity: [
    "Click Start Login to generate your Google OAuth link.",
    "Click Open Login Link and sign in with your Google account.",
    "If the browser shows a callback or completes automatically, click Activate Account.",
  ],
  codex: [
    "Click Start Login to request your OpenAI device code.",
    "Click Copy Code, then click Open Login Link and enter the code.",
    "Wait a few seconds for auto-activation (or click Activate Account).",
  ],
  copilot: [
    "Click Start Login to request your GitHub device code.",
    "Click Copy Code, then click Open Login Link and authorize GitHub.",
    "Wait for auto-activation into copilot-pool.",
  ],
};

function formatArgs(args: string[]): string {
  return args.map((arg) => (/\s/.test(arg) ? `"${arg.replace(/"/g, '\\"')}"` : arg)).join(" ");
}

/** Quote-aware shell argument parser respecting "..." and '...' without breaking spaces. */
function parseShellArgs(raw: string): string[] {
  const result: string[] = [];
  const regex = /"((?:\\.|[^"\\])*)"|'([^']*)'|(\S+)/g;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(raw)) !== null) {
    if (match[1] !== undefined) {
      result.push(match[1].replace(/\\(["\\])/g, "$1"));
    } else if (match[2] !== undefined) {
      result.push(match[2]);
    } else if (match[3] !== undefined) {
      result.push(match[3]);
    }
  }
  return result;
}

export default function LoginSessionModal({
  identity,
  service,
  cliStatus,
  onClose,
  onAuthenticated,
  onOpenNetworkSettings,
}: LoginSessionModalProps) {
  const defaultLoginArgs = cliStatus?.default_login_cmd ?? [service];
  const defaultRunArgs = cliStatus?.default_run_cmd ?? [service, "-p"];

  const [loginCmd, setLoginCmd] = useState(formatArgs(defaultLoginArgs));
  const [completionCmd, setCompletionCmd] = useState(formatArgs(defaultRunArgs));
  const [promptMode, setPromptMode] = useState<"arg" | "stdin">(
    cliStatus?.default_prompt_mode ?? "arg"
  );
  const [commandsCustomized, setCommandsCustomized] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const [showOutput, setShowOutput] = useState(true);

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
      // NEVER send command overrides unless the user explicitly edited them.
      const payload = commandsCustomized
        ? {
            login_command: parseShellArgs(loginCmd),
            completion_command: parseShellArgs(completionCmd),
            prompt_mode: promptMode,
          }
        : {};
      if (commandsCustomized && (!payload.login_command || payload.login_command.length === 0)) {
        throw new Error("Login command cannot be empty.");
      }
      const created = await startIdentityLogin(identity.id, service, payload);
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

  const resetToDefaults = () => {
    setLoginCmd(formatArgs(defaultLoginArgs));
    setCompletionCmd(formatArgs(defaultRunArgs));
    setPromptMode(cliStatus?.default_prompt_mode ?? "arg");
    setCommandsCustomized(false);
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
              <ol className="space-y-2 rounded-xl border border-slate-800 bg-slate-950/60 p-4 text-xs text-slate-300">
                {SERVICE_STEPS[service].map((step, index) => (
                  <li key={step} className="flex items-start gap-2.5">
                    <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-full bg-indigo-500/20 text-[10px] font-bold text-indigo-300">
                      {index + 1}
                    </span>
                    <span className="pt-0.5 leading-relaxed">{step}</span>
                  </li>
                ))}
              </ol>

              {cliStatus && !cliStatus.installed && (
                <div className="rounded-xl border border-amber-500/30 bg-amber-950/30 p-3.5 text-xs text-amber-200">
                  <p className="font-medium">
                    {cliStatus.display_name} was not detected on your WSL PATH.
                  </p>
                  <code className="mt-1.5 block rounded bg-slate-950 px-2.5 py-1.5 font-mono text-[11px] text-amber-200">
                    {cliStatus.install_hint}
                  </code>
                </div>
              )}

              <div className="rounded-xl border border-slate-800 bg-slate-950/50 p-3">
                <button
                  type="button"
                  onClick={() => setShowAdvanced((prev) => !prev)}
                  className="flex w-full items-center justify-between text-xs font-medium text-slate-400 hover:text-white"
                >
                  <span>
                    Advanced CLI Commands{commandsCustomized ? " (customized)" : " (default)"}
                  </span>
                  <span>{showAdvanced ? "Hide" : "Customize"}</span>
                </button>
                {showAdvanced && (
                  <div className="mt-3 space-y-3 border-t border-slate-800 pt-3">
                    <label className="block space-y-1 text-xs">
                      <span className="text-slate-400">Login Command</span>
                      <input
                        type="text"
                        value={loginCmd}
                        onChange={(e) => {
                          setLoginCmd(e.target.value);
                          setCommandsCustomized(true);
                        }}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <label className="block space-y-1 text-xs">
                      <span className="text-slate-400">Completion Command</span>
                      <input
                        type="text"
                        value={completionCmd}
                        onChange={(e) => {
                          setCompletionCmd(e.target.value);
                          setCommandsCustomized(true);
                        }}
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-3 py-2 font-mono text-xs text-white focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                    <div className="flex items-center justify-between gap-2">
                      <select
                        value={promptMode}
                        onChange={(e) => {
                          setPromptMode(e.target.value as "arg" | "stdin");
                          setCommandsCustomized(true);
                        }}
                        className="rounded-lg border border-slate-700 bg-slate-900 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                      >
                        <option value="arg">arg (append prompt to argv)</option>
                        <option value="stdin">stdin (pipe prompt)</option>
                      </select>
                      {commandsCustomized && (
                        <button
                          type="button"
                          onClick={resetToDefaults}
                          className="text-xs text-indigo-300 hover:text-indigo-200"
                        >
                          Reset to defaults
                        </button>
                      )}
                    </div>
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
                  {starting ? "Starting Login…" : "Start Login"}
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
                <code className="max-w-sm truncate text-[11px] text-slate-500">
                  {formatArgs(session.login_command)}
                </code>
              </div>

              {session.auth_url && (
                <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-indigo-500/40 bg-indigo-500/10 p-4">
                  <div className="min-w-0 flex-1">
                    <p className="text-xs font-semibold text-indigo-200">
                      Step 1 — Open Login Page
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
                    <p className="text-xs font-medium text-emerald-200">
                      Step 2 — Enter This Code
                    </p>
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
                  Connected and activated! Added to{" "}
                  <code className="text-white">
                    {cliStatus?.default_pool ?? `${service}-pool`}
                  </code>{" "}
                  and <code className="text-white">default</code>.
                </div>
              )}

              {session.status === "failed" && (
                <div className="space-y-2 rounded-xl border border-rose-500/40 bg-rose-950/40 p-3.5 text-xs text-rose-100">
                  {session.friendly_error ? (
                    <>
                      <p className="font-semibold text-rose-200">Why this failed</p>
                      <p>{session.friendly_error}</p>
                      {session.friendly_error.toLowerCase().includes("proxy") && (
                        <button
                          type="button"
                          onClick={onOpenNetworkSettings}
                          className="mt-1 rounded-lg bg-amber-500/20 px-3 py-1.5 text-xs font-semibold text-amber-200 ring-1 ring-inset ring-amber-500/40 hover:bg-amber-500/30"
                        >
                          Open Network Settings
                        </button>
                      )}
                    </>
                  ) : (
                    <p>{session.error_message ?? "Login failed."}</p>
                  )}
                </div>
              )}

              {!isTerminalState && (
                <form
                  onSubmit={(e) => void handleSendInput(e)}
                  className="flex flex-wrap gap-2"
                >
                  <input
                    type="text"
                    value={inputText}
                    onChange={(e) => setInputText(e.target.value)}
                    placeholder="Optional: paste verification code or reply…"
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

              <div className="rounded-xl border border-slate-800 bg-slate-950/70">
                <button
                  type="button"
                  onClick={() => setShowOutput((prev) => !prev)}
                  className="flex w-full items-center justify-between px-3 py-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500 hover:text-slate-300"
                >
                  <span>Live CLI Output ({session.output_lines.length} lines)</span>
                  <span>{showOutput ? "Hide" : "Show"}</span>
                </button>
                {showOutput && (
                  <pre
                    ref={outputRef}
                    className="max-h-48 min-h-[100px] overflow-y-auto whitespace-pre-wrap border-t border-slate-800 p-3 font-mono text-[11px] leading-relaxed text-slate-300"
                  >
                    {session.output_lines.length > 0
                      ? session.output_lines.join("\n")
                      : "Waiting for CLI output…"}
                  </pre>
                )}
              </div>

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
