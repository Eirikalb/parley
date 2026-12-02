import { useEffect, useRef } from "react";
import { useStore } from "../../lib/store";
import { Logo } from "../Header";
import { Lightbox } from "../viewer/Lightbox";
import { CallBar } from "./CallBar";
import { Home } from "./Home";
import { useNav } from "./nav";
import { ScreenView, Thread } from "./Thread";
import "./phone.css";

/**
 * Parley on a phone. The job is the call plus a glance at what needs you, then
 * one session at a time: read it, approve, reply. One column, one thumb, the
 * call control always at the bottom.
 */
export function PhoneApp() {
  const view = useNav((n) => n.view);
  useFollowTheCall();
  return (
    <div className="phone">
      <PhoneTop />
      <div className="phone-main">
        {view.kind === "home" && <Home />}
        {view.kind === "session" && <Thread id={view.id} />}
        {view.kind === "screen" && <ScreenView />}
      </div>
      <CallBar />
      <Lightbox />
    </div>
  );
}

function PhoneTop() {
  const connected = useStore((s) => s.connected);
  const config = useStore((s) => s.config);
  const name = useStore((s) => s.name);
  return (
    <header className="phone-top">
      <Logo />
      {config?.demo && <span className="chip chip-demo">demo</span>}
      <span className="topbar-spacer" />
      <span className={`conn${connected ? " ok" : ""}`} role="status">
        <span className="conn-dot" /> {connected ? "live" : "reconnecting…"}
      </span>
      <span className="phone-me" title={config?.is_host ? "Host: you can approve and steer" : "Guest: you can talk and watch"}>
        {name || "you"}
        <span className="role">{config?.is_host ? "host" : "guest"}</span>
      </span>
    </header>
  );
}

/** When Parley (or anyone) puts something on screen and "follow" is on, go to it. */
function useFollowTheCall() {
  const artifact = useStore((s) => s.artifact);
  const opened = useRef(Date.now());
  useEffect(() => {
    // What was already on screen when the page opened isn't news.
    if (!artifact || artifact.ts < opened.current || !useStore.getState().follow) return;
    // Don't yank the page away from someone mid-reply.
    const typing = document.activeElement?.tagName === "TEXTAREA" || document.activeElement?.tagName === "INPUT";
    if (typing) return;
    useNav.getState().go(artifact.session_id ? { kind: "session", id: artifact.session_id } : { kind: "screen" });
  }, [artifact]);
}
