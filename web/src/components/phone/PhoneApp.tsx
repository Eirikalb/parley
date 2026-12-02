import { useEffect, useRef, useState } from "react";
import { reloadForUpdate, useCall } from "../../lib/call";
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
  const backWarning = useBackGuard();
  return (
    <div className="phone">
      <PhoneTop />
      <div className="phone-main">
        {view.kind === "home" && <Home />}
        {view.kind === "session" && <Thread id={view.id} />}
        {view.kind === "screen" && <ScreenView />}
      </div>
      <UpdateBar />
      {backWarning && (
        <div className="phone-toast" role="alert">
          You're on a call. Press back again to leave, or tap End.
        </div>
      )}
      <CallBar />
      <Lightbox />
    </div>
  );
}

/** A fix went live while this page was open: offer the new version. */
export function UpdateBar() {
  const updated = useStore((s) => s.updated);
  const onCall = useCall().state === "connected";
  if (!updated) return null;
  return (
    <button className="phone-update" onClick={reloadForUpdate}>
      Parley was updated. <b>Reload</b>
      {onCall && <span className="dim"> · then start the call again</span>}
    </button>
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

/**
 * Android's back button on the list would leave Parley, and when the camera opened the tab,
 * Chrome closes it: the call ends. During a call, one extra step sits under the list. The first
 * back only warns; a second one within three seconds leaves.
 */
function useBackGuard() {
  const call = useCall();
  const onCall = call.state === "connected" || call.link === "rejoining";
  const [warn, setWarn] = useState(false);
  useEffect(() => {
    if (!onCall) return;
    const guard = () => {
      if (!history.state?.parley) history.pushState({ parley: { kind: "home" }, guard: true }, "");
    };
    guard();
    let timer: number | undefined;
    const onPop = (e: PopStateEvent) => {
      if (e.state?.parley) return; // still inside Parley: a session back to the list
      setWarn(true);
      clearTimeout(timer);
      timer = window.setTimeout(() => {
        setWarn(false);
        guard();
      }, 3000);
    };
    window.addEventListener("popstate", onPop);
    return () => {
      window.removeEventListener("popstate", onPop);
      clearTimeout(timer);
      setWarn(false);
    };
  }, [onCall]);
  return warn;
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
