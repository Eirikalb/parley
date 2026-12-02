import { create } from "zustand";

/** Where the phone is: the "what needs me" list, one session, or what's on screen. */
export type View = { kind: "home" } | { kind: "session"; id: string } | { kind: "screen" };

interface Nav {
  view: View;
  go: (v: View) => void;
  back: () => void;
}

/**
 * Each step into a session is a browser history entry, so the phone's own back
 * gesture (iOS swipe, Android back) returns to the list instead of leaving Parley.
 */
export const useNav = create<Nav>((set, get) => ({
  view: { kind: "home" },
  go: (view) => {
    const cur = get().view;
    if (JSON.stringify(cur) === JSON.stringify(view)) return;
    if (view.kind === "home") return get().back();
    if (cur.kind === "home") history.pushState({ parley: view }, "");
    else history.replaceState({ parley: view }, "");
    set({ view });
  },
  back: () => {
    if (history.state?.parley) history.back();
    else set({ view: { kind: "home" } });
  },
}));

if (typeof window !== "undefined") {
  window.addEventListener("popstate", (e) => {
    useNav.setState({ view: (e.state?.parley as View | undefined) ?? { kind: "home" } });
  });
}
