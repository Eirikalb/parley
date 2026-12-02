import { Check, Link2, ShieldAlert, Smartphone, Users } from "lucide-react";
import { useState } from "react";
import { reloadForUpdate, useCall } from "../lib/call";
import { useShallow } from "zustand/react/shallow";
import { useStore } from "../lib/store";
import { PhonePair } from "./PhonePair";

export function Logo() {
  return (
    <span className="logo">
      <svg viewBox="0 0 32 32" width="22" height="22" aria-hidden>
        <rect width="32" height="32" rx="9" fill="var(--logo-bg)" />
        <g fill="var(--accent)">
          <rect x="7" y="12" width="3" height="8" rx="1.5" />
          <rect x="12.5" y="8" width="3" height="16" rx="1.5" />
          <rect x="18" y="10.5" width="3" height="11" rx="1.5" />
          <rect x="23.5" y="13.5" width="3" height="5" rx="1.5" />
        </g>
      </svg>
      parley
    </span>
  );
}

export function Header() {
  const config = useStore((s) => s.config);
  const connected = useStore((s) => s.connected);
  const room = useStore((s) => s.room);
  const name = useStore((s) => s.name);
  const call = useCall();
  const [copied, setCopied] = useState(false);
  const [pairing, setPairing] = useState(false);
  const updated = useStore((s) => s.updated);

  const invite = async () => {
    const url = `${location.origin}${location.pathname}?room=${encodeURIComponent(room)}`;
    await navigator.clipboard.writeText(url);
    setCopied(true);
    setTimeout(() => setCopied(false), 1800);
  };

  const local = /^(localhost|127\.0\.0\.1|\[::1\])$/.test(location.hostname);
  const focus = useStore((s) => s.focus);
  const waiting = useStore(useShallow((s) => Object.values(s.sessions).filter((x) => x.pending_approval)));

  return (
    <header className="topbar">
      <Logo />
      <span className="room-chip" title="Everyone with the link joins this room">
        <Users size={13} /> {room}
      </span>
      {config?.demo && <span className="chip chip-demo">demo sessions</span>}
      {waiting.length > 0 && (
        <button className="chip chip-approval" onClick={() => focus(waiting[0]!.id)} title="Jump to the session waiting for you">
          <ShieldAlert size={13} /> {waiting.length} approval{waiting.length > 1 ? "s" : ""} waiting
        </button>
      )}
      {updated && (
        <button className="chip chip-jev" onClick={reloadForUpdate} title="A newer version of Parley is live">
          Updated · reload
        </button>
      )}
      <span className="topbar-spacer" />
      <span className={`conn${connected ? " ok" : ""}`} title={connected ? "Live updates connected" : "Reconnecting to the Parley server"}>
        <span className="conn-dot" /> {connected ? "live" : "reconnecting"}
      </span>
      <span className={`chip ${config?.has_jev ? "chip-jev" : ""}`} title={config?.has_jev ? "Decisions by Jev (TypeSafe)" : "No Jev key: decisions use heuristics"}>
        {config?.has_jev ? "Jev on" : "heuristics"}
      </span>
      <button
        className="btn btn-ghost btn-sm"
        onClick={invite}
        title={local ? "Copy a link. Others on your network can join if you started Parley with --share." : "Copy the invite link"}
      >
        {copied ? <Check size={14} /> : <Link2 size={14} />} {copied ? "Copied" : "Invite"}
      </button>
      {config?.can_pair && config.public_url && (
        <button className="btn btn-ghost btn-sm" onClick={() => setPairing(true)} title="Open Parley on your phone, as the host">
          <Smartphone size={14} /> Phone
        </button>
      )}
      {pairing && <PhonePair onClose={() => setPairing(false)} />}
      <span className="me" title={config?.is_host ? "You are the host: you can approve and steer" : "Guest: you can talk and watch"}>
        {name || "you"}
        <span className="role">{config?.is_host ? "host" : "guest"}</span>
        {call.state === "connected" && <span className="on-call">on call</span>}
      </span>
    </header>
  );
}
