import { create } from "zustand";

/** How this person likes to read. Kept in this browser; never shared with the call. */
interface Prefs {
  wrap: boolean;
  split: boolean;
  wide: boolean;
}
const KEY = "parley.viewer";
const defaults: Prefs = { wrap: false, split: false, wide: false };

function load(): Prefs {
  try {
    return { ...defaults, ...JSON.parse(localStorage.getItem(KEY) ?? "{}") };
  } catch {
    return defaults;
  }
}

export const usePrefs = create<Prefs & { toggle: (k: keyof Prefs) => void }>((set, get) => ({
  ...load(),
  toggle: (k) => {
    set({ [k]: !get()[k] });
    const { wrap, split, wide } = get();
    try {
      localStorage.setItem(KEY, JSON.stringify({ wrap, split, wide }));
    } catch {
      /* private mode: lasts until reload */
    }
  },
}));
