import { useEffect, useState } from "react";
import { CallDock } from "./components/CallDock";
import { Feed } from "./components/Feed";
import { Header } from "./components/Header";
import { Onboarding } from "./components/Onboarding";
import { SessionRail } from "./components/SessionRail";
import { Lightbox } from "./components/viewer/Lightbox";
import { PhoneApp } from "./components/phone/PhoneApp";
import { Stage } from "./components/Stage";
import { Unpaired } from "./components/PhonePair";
import { api, NotPaired } from "./lib/api";
import { CallProvider } from "./lib/call";
import { usePhone } from "./lib/usePhone";
import { usePrefs } from "./lib/prefs";
import { useStore } from "./lib/store";
import { useServerEvents } from "./lib/useServerEvents";

export default function App() {
  const config = useStore((s) => s.config);
  const setConfig = useStore((s) => s.setConfig);
  const name = useStore((s) => s.name);
  const onScreen = useStore((s) => s.tab === "screen" && !!s.artifact && !!s.focusId);
  const wide = usePrefs((p) => p.wide) && onScreen;
  const [err, setErr] = useState<unknown>(null);
  const phone = usePhone();
  useServerEvents();

  useEffect(() => {
    api.config().then(setConfig).catch(setErr);
  }, [setConfig]);

  useJumpKeys();

  if (err instanceof NotPaired) return <Unpaired />;
  if (err) return <div className="fatal">Can't reach the Parley server. Is <code>parley up</code> running?</div>;
  if (!config) return <div className="boot" />;
  if (!name || (!config.has_voice && config.is_host)) return <Onboarding />;

  // The call sits above both layouts, so turning the phone (or resizing a window) never drops it.
  return (
    <CallProvider>
      {phone ? (
        <PhoneApp />
      ) : (
        <div className="app">
          <Header />
          <div className={`workspace${wide ? " wide" : ""}`}>
            <SessionRail />
            <Stage />
            <Feed />
          </div>
          <CallDock />
          <Lightbox />
        </div>
      )}
    </CallProvider>
  );
}

/** j / k move between sessions, the way you'd move between messages. */
function useJumpKeys() {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement;
      if (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || e.metaKey || e.ctrlKey) return;
      if (e.key !== "j" && e.key !== "k") return;
      const st = useStore.getState();
      const ids = [...document.querySelectorAll<HTMLElement>(".rail .card")].map((el) => el.dataset.id).filter(Boolean) as string[];
      if (!ids.length) return;
      const i = Math.max(0, ids.indexOf(st.focusId ?? ""));
      const next = e.key === "j" ? Math.min(ids.length - 1, i + 1) : Math.max(0, i - 1);
      st.focus(ids[next]!);
      document.querySelector(`.rail .card[data-id="${ids[next]}"]`)?.scrollIntoView({ block: "nearest" });
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
}
