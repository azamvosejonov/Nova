/** NOVA's UI primitives.
 *
 * Every screen is built from these. If a screen needs a variant that isn't
 * here, it belongs here — not inline — so the system stays one system.
 */

import { useEffect, useId, useRef } from "react";
import type { ButtonHTMLAttributes, ReactNode } from "react";
import { AlertTriangle, ArrowLeft, Check, Info, Loader2, ShieldAlert, WifiOff } from "lucide-react";

import { useI18n } from "../i18n";

export type Tone = "neutral" | "accent" | "warn" | "danger" | "positive" | "info";

/* ------------------------------------------------------------------ mark */

/** The NOVA mark: a core with a watching ring. Drawn, so it inherits colour. */
export function Mark({ size = 18 }: { size?: number }) {
  return (
    <svg
      className="brand-mark"
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="4.5" fill="currentColor" />
      <circle cx="12" cy="12" r="9.5" stroke="currentColor" strokeOpacity="0.34" strokeWidth="1.4" />
    </svg>
  );
}

/* ---------------------------------------------------------------- button */

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: "secondary" | "primary" | "ghost" | "danger";
  size?: "sm" | "md" | "lg";
  block?: boolean;
  loading?: boolean;
  icon?: ReactNode;
}

export function Button({
  variant = "secondary",
  size = "md",
  block,
  loading,
  icon,
  children,
  disabled,
  className = "",
  ...rest
}: ButtonProps) {
  return (
    <button
      className={`btn ${className}`.trim()}
      data-variant={variant}
      data-size={size}
      data-block={block || undefined}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...rest}
    >
      {loading ? <Loader2 size={15} className="spin" aria-hidden="true" /> : icon}
      {children}
    </button>
  );
}

export function IconButton({
  label,
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { label: string }) {
  return (
    <button className="icon-btn" aria-label={label} title={label} {...rest}>
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ card */

export function Card({
  children,
  level = "default",
  pad,
  tone,
  className = "",
  ...rest
}: {
  children: ReactNode;
  level?: "default" | "elevated" | "flat" | "quiet";
  pad?: "tight" | "none";
  tone?: "attention" | "danger" | "warn";
  className?: string;
} & React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={`card ${className}`.trim()}
      data-level={level === "default" ? undefined : level}
      data-pad={pad}
      data-tone={tone}
      {...rest}
    >
      {children}
    </div>
  );
}

/** A card that is genuinely a button — real element, real keyboard behaviour,
 *  rather than a div wearing role="button". */
export function CardButton({
  children,
  tone,
  level = "default",
  pad,
  className = "",
  ...rest
}: {
  children: ReactNode;
  tone?: "attention" | "danger" | "warn";
  level?: "default" | "elevated" | "flat" | "quiet";
  pad?: "tight" | "none";
  className?: string;
} & ButtonHTMLAttributes<HTMLButtonElement>) {
  return (
    <button
      className={`card card-interactive ${className}`.trim()}
      data-level={level === "default" ? undefined : level}
      data-pad={pad}
      data-tone={tone}
      {...rest}
    >
      {children}
    </button>
  );
}

/* ------------------------------------------------------------------ chip */

export function Chip({
  children,
  tone = "neutral",
  outline,
  icon,
}: {
  children: ReactNode;
  tone?: Tone;
  outline?: boolean;
  icon?: ReactNode;
}) {
  return (
    <span className="chip" data-tone={tone === "neutral" ? undefined : tone} data-outline={outline || undefined}>
      {icon}
      {children}
    </span>
  );
}

/* --------------------------------------------------------------- banner */

const BANNER_ICON: Record<string, ReactNode> = {
  warn: <AlertTriangle size={15} />,
  danger: <ShieldAlert size={15} />,
  accent: <Info size={15} />,
  neutral: <Info size={15} />,
};

export function Banner({
  children,
  tone = "neutral",
  icon,
}: {
  children: ReactNode;
  tone?: "neutral" | "accent" | "warn" | "danger";
  icon?: ReactNode;
}) {
  return (
    <div className="banner" data-tone={tone === "neutral" ? undefined : tone}>
      {icon ?? BANNER_ICON[tone]}
      <span className="grow">{children}</span>
    </div>
  );
}

/* --------------------------------------------------------------- states */

export function EmptyState({
  icon,
  title,
  body,
  action,
}: {
  icon?: ReactNode;
  title: string;
  body?: string;
  action?: ReactNode;
}) {
  return (
    <div className="empty">
      {icon && <div className="empty-icon">{icon}</div>}
      <p className="lead">{title}</p>
      {body && <p className="empty-body">{body}</p>}
      {action}
    </div>
  );
}

/** Skeletons, shaped like the content they stand in for. */
export function Skeleton({ height = 16, width = "100%", radius }: {
  height?: number | string;
  width?: number | string;
  radius?: string;
}) {
  return <div className="skeleton" style={{ height, width, borderRadius: radius }} aria-hidden="true" />;
}

export function LoadingCards({ count = 3 }: { count?: number }) {
  const { t } = useI18n();
  return (
    <div className="stack stack-3" aria-busy="true" aria-live="polite">
      <span className="sr-only">{t("states.loading")}</span>
      {Array.from({ length: count }, (_, i) => (
        <Skeleton key={i} height={128} radius="var(--r-lg)" />
      ))}
    </div>
  );
}

export function LoadingPage() {
  const { t } = useI18n();
  return (
    <div className="stack stack-6" aria-busy="true" aria-live="polite">
      <span className="sr-only">{t("states.loading")}</span>
      <div className="stack stack-2">
        <Skeleton height={38} width="46%" />
        <Skeleton height={20} width="30%" />
      </div>
      <LoadingCards />
    </div>
  );
}

/** Errors are named and human — never a status code. */
export function ErrorState({ kind, onRetry }: { kind: string; onRetry?: () => void }) {
  const { t } = useI18n();

  const copy: Record<string, { title: string; body: string }> = {
    offline: { title: t("states.offline"), body: t("states.offlineBody") },
    reasoning_unavailable: { title: t("states.aiUnavailable"), body: t("states.aiUnavailableBody") },
    not_found: { title: t("states.notFound"), body: t("states.notFoundBody") },
    rate_limited: { title: t("states.rateLimited"), body: t("states.rateLimitedBody") },
    not_configured: { title: t("integrations.notConfigured"), body: t("integrations.notConfiguredBody") },
    auth_expired: { title: t("integrations.expired"), body: t("states.reconnectBody") },
  };
  const { title, body } = copy[kind] ?? { title: t("states.error"), body: t("states.errorBody") };

  return (
    <div className="empty" role="alert">
      <div className="empty-icon">
        {kind === "offline" ? <WifiOff size={20} /> : <AlertTriangle size={20} />}
      </div>
      <p className="lead">{title}</p>
      <p className="empty-body">{body}</p>
      {onRetry && (
        <Button onClick={onRetry} style={{ marginTop: "var(--s2)" }}>
          {t("states.retry")}
        </Button>
      )}
    </div>
  );
}

/* --------------------------------------------------------------- drawer */

/** A side panel that owns Escape, scroll-lock, focus and the scrim — so no
 *  caller can forget any of them. */
export function Drawer({
  label,
  onClose,
  children,
  locked = false,
  actions,
}: {
  label: string;
  onClose: () => void;
  children: ReactNode;
  locked?: boolean;
  actions?: ReactNode;
}) {
  const { t } = useI18n();
  const closeRef = useRef<HTMLButtonElement>(null);
  const titleId = useId();

  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !locked) onClose();
    };
    window.addEventListener("keydown", onKey);
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      document.body.style.overflow = previous;
    };
  }, [onClose, locked]);

  return (
    <>
      <button className="scrim" onClick={onClose} aria-label={t("common.close")} tabIndex={-1} />
      <aside className="drawer" role="dialog" aria-modal="true" aria-labelledby={titleId}>
        <div className="drawer-head">
          <button
            ref={closeRef}
            className="btn"
            data-variant="ghost"
            data-size="sm"
            onClick={onClose}
          >
            <ArrowLeft size={15} />
            {t("detail.back")}
          </button>
          <span id={titleId} className="sr-only">{label}</span>
          {actions && <span style={{ marginInlineStart: "auto" }}>{actions}</span>}
        </div>
        <div className="drawer-body">{children}</div>
      </aside>
    </>
  );
}

/* ---------------------------------------------------------------- modal */

export function Modal({
  label,
  onClose,
  children,
}: {
  label: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const titleId = useId();
  const ref = useRef<HTMLDivElement>(null);

  useEffect(() => {
    ref.current?.querySelector<HTMLElement>("button, [href], input")?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <>
      <button className="scrim" onClick={onClose} tabIndex={-1} aria-hidden="true" />
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby={titleId} ref={ref}>
        <span id={titleId} className="sr-only">{label}</span>
        {children}
      </div>
    </>
  );
}

/* ---------------------------------------------------------- section head */

export function SectionHead({
  title,
  hint,
  action,
}: {
  title: string;
  hint?: string;
  action?: ReactNode;
}) {
  return (
    <div className="between section-head">
      <div className="stack stack-1">
        <h2 className="eyebrow">{title}</h2>
        {hint && <p className="meta">{hint}</p>}
      </div>
      {action}
    </div>
  );
}

/** A confirmed-good moment. Used for "Alarm set", "Plan accepted". */
export function DoneNote({ children }: { children: ReactNode }) {
  return (
    <span className="row meta" style={{ color: "var(--positive)" }}>
      <Check size={14} />
      {children}
    </span>
  );
}
