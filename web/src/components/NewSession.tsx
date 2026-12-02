import { X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { AttachButtons, AttachmentTray, DropHint, useAttachments } from "./Attach";

export function NewSession({ onClose }: { onClose: () => void }) {
  const sessions = useStore((s) => s.sessions);
  const name = useStore((s) => s.name);
  const focus = useStore((s) => s.focus);
  const repos = useMemo(() => {
    const m = new Map<string, string>();
    Object.values(sessions).forEach((s) => s.cwd && !s.cwd.startsWith("~/code/acme") && m.set(s.cwd, s.repo));
    return [...m.entries()].slice(0, 20);
  }, [sessions]);
  const [cwd, setCwd] = useState(repos[0]?.[0] ?? "");
  const [prompt, setPrompt] = useState("");
  const att = useAttachments("new");
  const [isolated, setIsolated] = useState(false);
  const [base, setBase] = useState("");
  const [known, setKnown] = useState<{ branches: string[]; default: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  // Suggestions only: the server resolves the branch, and says so if it can't.
  useEffect(() => {
    setKnown(null);
    if (!isolated || !cwd) return;
    let stale = false;
    const t = setTimeout(() => {
      api.branches(cwd).then(
        (b) => !stale && setKnown(b),
        () => {},
      );
    }, 250);
    return () => {
      stale = true;
      clearTimeout(t);
    };
  }, [isolated, cwd]);

  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      const by = name || "you";
      const s = isolated ? (await api.workspace(cwd, base, prompt, by, att.ids)).session : await api.start(cwd, prompt, by, att.ids);
      att.clear();
      if (s) focus(s.id);
      onClose();
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal" onMouseDown={(e) => e.stopPropagation()} {...att.drop}>
        {att.dragging && <DropHint where="the new session" />}
        <div className="modal-head">
          <span>New Claude Code session</span>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <label className="field">
          <span>Repository</span>
          <input list="parley-repos" value={cwd} onChange={(e) => {
              setCwd(e.target.value);
              setBase(""); // a branch belongs to the repository it was picked for
            }} placeholder="/path/to/repo" className="mono" />
          <datalist id="parley-repos">
            {repos.map(([path, repo]) => (
              <option key={path} value={path}>
                {repo}
              </option>
            ))}
          </datalist>
        </label>
        <label className="check-field">
          <input type="checkbox" checked={isolated} onChange={(e) => setIsolated(e.target.checked)} />
          <span>New workspace from a branch</span>
        </label>
        {isolated && (
          <label className="field">
            <span>Start from</span>
            <input
              list="parley-branches"
              value={base}
              onChange={(e) => setBase(e.target.value)}
              placeholder={known?.default || "default branch"}
              className="mono"
            />
            <datalist id="parley-branches">
              {known?.branches.map((b) => (
                <option key={b} value={b} />
              ))}
            </datalist>
            <small className="fine">A separate worktree on a new branch. Uncommitted changes stay where they are.</small>
          </label>
        )}
        <label className="field">
          <span>Task</span>
          <textarea
            rows={4}
            onPaste={att.onPaste}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="What should it do? Or just say it on the call: “start a session in acme-web to fix the flaky checkout test”."
            onKeyDown={(e) => e.key === "Enter" && (e.metaKey || e.ctrlKey) && cwd && prompt.trim() && !busy && !att.busy && !att.failed && submit()}
          />
        </label>
        <AttachmentTray att={att} />
        <AttachButtons att={att} onError={setErr} />
        {err && <div className="form-error">{err}</div>}
        <div className="modal-foot">
          <span className="hint">Tools that change things ask for approval first. Reads go through.</span>
          <button className="btn btn-primary" disabled={!cwd || !prompt.trim() || busy || att.busy || att.failed} onClick={submit}>
            {busy ? (isolated ? "Creating workspace…" : "Starting…") : "Start session"}
          </button>
        </div>
      </div>
    </div>
  );
}
