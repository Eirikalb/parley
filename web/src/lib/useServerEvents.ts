import { useEffect } from "react";
import { api } from "./api";
import { earcons } from "./earcons";
import { useStore } from "./store";

let lastClick = 0;

/** One WebSocket to the Parley server; reconnects forever. */
export function useServerEvents() {
  useEffect(() => {
    let ws: WebSocket | null = null;
    let stopped = false;
    let retry = 0;
    let pending: number | undefined;
    let hiddenAt = 0;

    const open = () => {
      const proto = location.protocol === "https:" ? "wss" : "ws";
      ws = new WebSocket(`${proto}://${location.host}/ws`);
      ws.onopen = () => {
        retry = 0;
        useStore.getState().setConnected(true);
        // The server may have restarted with new settings (a merge with --follow, phone mode on).
        api.config().then(useStore.getState().setConfig).catch(() => {});
      };
      ws.onclose = () => {
        useStore.getState().setConnected(false);
        if (!stopped) pending = window.setTimeout(open, Math.min(5000, 400 * 2 ** retry++));
      };
      ws.onmessage = (m) => {
        const { type, payload } = JSON.parse(m.data);
        const st = useStore.getState();
        switch (type) {
          case "snapshot":
            st.snapshot(payload);
            break;
          case "session.updated":
            st.upsertSession(payload);
            break;
          case "session.event":
            st.addEvent(payload);
            if (payload.kind === "tool" && Date.now() - lastClick > 1200) {
              lastClick = Date.now();
              earcons.click();
            }
            break;
          case "decision":
            st.addDecision(payload);
            break;
          case "artifact.show":
            st.showArtifact(payload);
            break;
          case "recap":
            st.addRecap(payload);
            break;
          case "announcement":
            st.announce(payload);
            if (payload.category === "approval" || payload.category === "question") earcons.needsYou();
            else if (payload.category === "blocked") earcons.error();
            else if (payload.category === "finished") earcons.done();
            break;
          case "config.changed":
            api.config().then(st.setConfig).catch(() => {});
            break;
        }
      };
    };
    // Back from a locked screen or another app, or the network returned: reconnect now, not after
    // the backoff. A socket that slept a while may be dead without knowing it, so start a fresh one;
    // the snapshot it sends brings everything up to date.
    const wake = () => {
      if (document.visibilityState === "hidden") {
        hiddenAt = Date.now();
        return;
      }
      const slept = hiddenAt && Date.now() - hiddenAt > 15000;
      api.config().then(useStore.getState().setConfig).catch(() => {}); // a fix may have gone live meanwhile
      hiddenAt = 0;
      if (ws?.readyState === WebSocket.OPEN && !slept) return;
      clearTimeout(pending);
      retry = 0;
      if (ws && ws.readyState !== WebSocket.CLOSED) {
        ws.onclose = null;
        ws.close();
        useStore.getState().setConnected(false);
      }
      open();
    };
    open();
    const ping = setInterval(() => ws?.readyState === WebSocket.OPEN && ws.send("ping"), 20000);
    document.addEventListener("visibilitychange", wake);
    window.addEventListener("online", wake);
    return () => {
      stopped = true;
      clearInterval(ping);
      clearTimeout(pending);
      document.removeEventListener("visibilitychange", wake);
      window.removeEventListener("online", wake);
      ws?.close();
    };
  }, []);
}
