import { ArrowRight, KeyRound } from "lucide-react";
import { useState } from "react";
import { api } from "../lib/api";
import { useStore } from "../lib/store";
import { Logo } from "./Header";

/** First run: a name, and (for the host) a Gemini key. Jev is optional. */
export function Onboarding() {
  const config = useStore((s) => s.config)!;
  const name = useStore((s) => s.name);
  const setName = useStore((s) => s.setName);
  const setConfig = useStore((s) => s.setConfig);
  const [draft, setDraft] = useState(name);
  const [gemini, setGemini] = useState("");
  const [jev, setJev] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const needKey = !config.has_voice && config.is_host;

  const submit = async () => {
    setErr(null);
    if (!draft.trim()) return setErr("What should Parley call you?");
    setBusy(true);
    try {
      if (needKey) {
        if (!gemini.trim()) throw new Error("Parley needs a Gemini key to talk.");
        await api.saveKeys({ GEMINI_API_KEY: gemini.trim(), ...(jev.trim() ? { JEV_API_KEY: jev.trim() } : {}) });
        setConfig(await api.config());
      }
      setName(draft.trim());
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="onboard">
      <div className="onboard-card">
        <Logo />
        <h1>Talk to all your coding agents at once.</h1>
        <p className="lead">
          Parley finds your Claude Code sessions, tells you which ones need you, relays what you say, and puts diffs on
          screen instead of reading them aloud. Jev decides when to interrupt you and when to push back.
        </p>
        <label className="field">
          <span>Your name</span>
          <input autoFocus value={draft} onChange={(e) => setDraft(e.target.value)} placeholder="So Parley can address you" onKeyDown={(e) => e.key === "Enter" && submit()} />
        </label>
        {needKey && (
          <>
            <label className="field">
              <span>
                <KeyRound size={13} /> Gemini API key <a href="https://aistudio.google.com/apikey" target="_blank" rel="noreferrer">get one</a>
              </span>
              <input type="password" value={gemini} onChange={(e) => setGemini(e.target.value)} placeholder="Voice and brain: Gemini Live" className="mono" />
            </label>
            <label className="field">
              <span>
                Jev API key <span className="dim">optional</span> <a href="https://typesafe.ai" target="_blank" rel="noreferrer">typesafe.ai</a>
              </span>
              <input type="password" value={jev} onChange={(e) => setJev(e.target.value)} placeholder="Calibrated decisions; heuristics without it" className="mono" />
            </label>
            <p className="fine">Keys are saved to ~/.parley/.env on this machine, never in the repository.</p>
          </>
        )}
        {!config.has_voice && !config.is_host && <p className="fine">The host hasn't added a voice key yet. You can still watch the sessions.</p>}
        {err && <div className="form-error">{err}</div>}
        <button className="btn btn-primary btn-lg" onClick={submit} disabled={busy}>
          {busy ? "Saving…" : "Continue"} <ArrowRight size={16} />
        </button>
      </div>
    </div>
  );
}
