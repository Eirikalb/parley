import { useEffect, useState } from "react";

/** A phone: narrow, or a phone on its side (short and touch-driven). Tablets in portrait count too. */
export const PHONE_QUERY = "(max-width: 820px), (pointer: coarse) and (max-height: 520px)";

export function usePhone() {
  const [phone, set] = useState(() => matchMedia(PHONE_QUERY).matches);
  useEffect(() => {
    const m = matchMedia(PHONE_QUERY);
    const on = () => set(m.matches);
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return phone;
}
