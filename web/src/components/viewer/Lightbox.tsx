import { X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { create } from "zustand";

const useBox = create<{ src: string | null; alt: string }>(() => ({ src: null, alt: "" }));
export const openLightbox = (src: string, alt: string) => useBox.setState({ src, alt });

/** A picture at full size. A native dialog, so Escape, focus and the backdrop behave. */
export function Lightbox() {
  const { src, alt } = useBox();
  const ref = useRef<HTMLDialogElement>(null);
  const [real, setReal] = useState(false);
  useEffect(() => {
    setReal(false);
    if (src) ref.current?.showModal();
  }, [src]);
  if (!src) return null;
  const close = () => useBox.setState({ src: null });
  return (
    <dialog
      ref={ref}
      className="lightbox"
      aria-label={alt || "Image"}
      onClose={close}
      onKeyDown={(e) => e.stopPropagation()}
      onClick={(e) => e.target === e.currentTarget && close()}
    >
      <img className={real ? "real" : ""} src={src} alt={alt} title={real ? "Fit to window" : "Actual size"} onClick={() => setReal(!real)} />
      <button className="icon-btn" aria-label="Close" onClick={close}>
        <X size={18} />
      </button>
    </dialog>
  );
}
