import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from "react";
import type { Tone } from "../lib/format";

const PATHS = {
  check: "M5 12.5l4.5 4.5L19 7.5",
  close: "M6 6l12 12M18 6L6 18",
  play: "M8 5.5v13l10.5-6.5z",
  dot: "M12 9a3 3 0 1 0 0 6a3 3 0 1 0 0-6",
  hold: "M9 6v12M15 6v12",
  spin: "M12 4a8 8 0 1 0 8 8",
  alert: "M12 4l9 16H3zM12 10v4M12 17.2v.1",
  plus: "M12 5v14M5 12h14",
  menu: "M4 7h16M4 12h16M4 17h16",
  arrow: "M5 12h14M13 6l6 6-6 6",
  download: "M12 4v11M7 11l5 5 5-5M5 20h14",
  flow: "M5 6h5v5H5zM14 13h5v5h-5zM10 8.5h6.5V13",
};

export function Icon({ name, size = 16 }: { name: keyof typeof PATHS; size?: number }) {
  return (
    <svg className={`icon icon-${name}`} width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={PATHS[name]} />
    </svg>
  );
}

const TONE_ICON: Record<Tone, keyof typeof PATHS> = { neutral: "dot", busy: "spin", hold: "hold", ok: "check", bad: "close" };

/** Status is always an icon plus a word, never colour alone. */
export function Status({ tone, children }: { tone: Tone; children: ReactNode }) {
  return (
    <span className={`status status-${tone}`}>
      <Icon name={TONE_ICON[tone]} size={12} />
      {children}
    </span>
  );
}

type ButtonProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary" | "danger" | "quiet";
  busy?: boolean;
};

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "secondary", busy, children, className = "", disabled, type = "button", ...rest },
  ref
) {
  return (
    <button ref={ref} type={type} className={`btn btn-${variant} ${className}`} disabled={disabled || busy} aria-busy={busy || undefined} {...rest}>
      {busy && <Icon name="spin" size={14} />}
      {children}
    </button>
  );
});

export function Notice({ tone = "bad", title, children, action }: { tone?: Tone; title: string; children?: ReactNode; action?: ReactNode }) {
  return (
    <div className={`notice notice-${tone}`} role={tone === "bad" ? "alert" : "status"}>
      <Icon name={tone === "ok" ? "check" : "alert"} />
      <div>
        <strong>{title}</strong>
        {children && <p>{children}</p>}
      </div>
      {action}
    </div>
  );
}

export function Empty({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className="empty">
      <strong>{title}</strong>
      {children && <p>{children}</p>}
    </div>
  );
}

export function Skeleton({ lines = 3, label = "Loading" }: { lines?: number; label?: string }) {
  return (
    <div className="skeleton" role="status" aria-label={label}>
      {Array.from({ length: lines }, (_, i) => <span key={i} />)}
    </div>
  );
}

export function Logo() {
  return (
    <span className="logo">
      <svg width="22" height="22" viewBox="0 0 24 24" aria-hidden="true">
        <path d="M1.5 14c3.5 0 4-4 7-4M15.5 14c3 0 3.5-4 7-4" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" />
        <rect x="10.6" y="4" width="2.8" height="16" rx="1.4" className="logo-bar" />
      </svg>
      Syntra
    </span>
  );
}
