import { Smartphone, X } from "lucide-react";
import { useEffect, useState } from "react";
import { api } from "../lib/api";
import { Logo } from "./Header";

/** On the host: a one-time QR code that makes the phone that scans it a host too. */
export function PhonePair({ onClose }: { onClose: () => void }) {
  const [pair, setPair] = useState<{ url: string; qr_svg: string; expires_in: number } | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => {
    api.pair().then(setPair, (e) => setErr(e instanceof Error ? e.message : String(e)));
  }, []);
  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal pair-modal" onMouseDown={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <span>
            <Smartphone size={15} /> Open Parley on your phone
          </span>
          <button className="icon-btn" onClick={onClose} aria-label="Close">
            <X size={16} />
          </button>
        </div>
        {err && <div className="form-error">{err}</div>}
        {pair && !pair.url && <p className="dim">Start Parley with <code>parley up --phone</code> to get an address your phone can reach.</p>}
        {pair?.url && (
          <>
            <div className="pair-qr" dangerouslySetInnerHTML={{ __html: pair.qr_svg }} />
            <p>Scan this with your phone's camera. That phone becomes a host: it can approve and steer sessions.</p>
            <p className="fine">
              Works once, for {Math.round(pair.expires_in / 60)} minutes. Treat it like a password. The phone stays paired until you
              run <code>parley phone --forget</code>.
            </p>
          </>
        )}
      </div>
    </div>
  );
}

/** Reached through the tunnel without pairing: say how to get in, and nothing else. */
export function Unpaired() {
  const expired = new URLSearchParams(location.search).get("pair") === "expired";
  const homeScreen = matchMedia("(display-mode: standalone)").matches || (navigator as { standalone?: boolean }).standalone;
  return (
    <div className="onboard">
      <div className="onboard-card">
        <Logo />
        <h1>Pair this device first.</h1>
        {expired && <div className="form-error">That pairing link was used already or has expired. Make a new one.</div>}
        <p className="lead">
          This Parley is private. On the computer running it, click <b>Phone</b> at the top, or run <code>parley phone</code>, and scan
          the code with this device's camera.
        </p>
        {homeScreen && (
          <p className="fine">
            Opened from the Home Screen? It keeps its own sign-in, apart from the browser. Pair in the browser first, then remove this icon
            and add Parley to the Home Screen again from there.
          </p>
        )}
      </div>
    </div>
  );
}
