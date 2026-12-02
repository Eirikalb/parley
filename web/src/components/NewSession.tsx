import { X } from "lucide-react";
import { useMemo, useState } from "react";
import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { AttachButtons, AttachmentTray, useAttachments } from "./Attach";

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
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const submit = async () => {
    setBusy(true);
    setErr(null);
    try {
      const s = await api.start(cwd, prompt, name || "you", att.ids);
      att.clear();
      focus(s.id);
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
        <div className="modal-head">
          <span>New Claude Code session</span>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        <label className="field">
          <span>Repository</span>
          <input list="parley-repos" value={cwd} onChange={(e) => setCwd(e.target.value)} placeholder="/path/to/repo" className="mono" />
          <datalist id="parley-repos">
            {repos.map(([path, repo]) => (
              <option key={path} value={path}>
                {repo}
              </option>
            ))}
          </datalist>
        </label>
        <label className="field">
          <span>Task</span>
          <textarea
            rows={4}
            onPaste={att.onPaste}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            placeholder="What should it do? Or just say it on the call: “start a session in acme-web to fix the flaky checkout test”."
            onKeyDown={(e) => e.key === "Enter" && (e.metaKey || e.ctrlKey) && cwd && prompt && !busy && !att.busy && submit()}
          />
        </label>
        <AttachmentTray att={att} />
        <AttachButtons att={att} onError={setErr} />
        {err && <div className="form-error">{err}</div>}
        <div className="modal-foot">
          <span className="hint">Tools that change things ask for approval first. Reads go through.</span>
          <button className="btn btn-primary" disabled={!cwd || !prompt || busy || att.busy} onClick={submit}>
            {busy ? "Starting…" : "Start session"}
          </button>
        </div>
      </div>
    </div>
  );
}
