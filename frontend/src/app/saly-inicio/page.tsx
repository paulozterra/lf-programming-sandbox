"use client";

import Link from "next/link";
import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import {
  SALY_LOGIN_ROUTE,
  SALY_THEME_KEY,
  salyClearRejectedSession,
  salyStoredTheme,
  salyTokens,
  salyVisualTokens,
  type SalyTheme,
} from "@/lib/sbx-saly-login";
import {
  SALY_ALL_COMPANIES,
  SALY_QUICK_MOBILE_VISIBLE,
  salyCheckSession,
  salyCompaniesOf,
  salyFetchContext,
  salyFetchHome,
  salyFormatDate,
  salyHomeErrors,
  salyHomeTexts,
  salyHomeScale,
  salyHomeTokens,
  salyInitials,
  salyLogout,
  salyNavFor,
  salyProfileLabel,
  salyQuickFor,
  salyScopeLabel,
  salyStoreScope,
  salyStoreSidebarCollapsed,
  salyStoredScope,
  salyStoredSidebarCollapsed,
  salyStoredToken,
  salyTaskDescriptions,
  salyValidScope,
  useSalyViewport,
  type SalyHomeContext,
  type SalyHomeData,
  type SalyHomeErrorCode,
  type SalyIconName,
} from "@/lib/sbx-saly-home";

const t = salyTokens;
const h = salyHomeTokens;
const m = h.measures;
const sc = salyHomeScale;
const SESSION_NOTICE_MILLISECONDS = m.session_notice_milliseconds;
const x = salyHomeTexts;

function el(name: string) {
  return { "data-sbx-el": `SBX-SALY-HOME-EL-${name}` };
}

function part(name: string, partName: string) {
  return { "data-sbx-part": `SBX-SALY-HOME-EL-${name}:${partName}` };
}

type Phase = "checking" | "expired" | "error" | "ready";
type DialogName = "profile" | "context" | "support" | null;
type ErrorState = { code: SalyHomeErrorCode; traceCode?: string };
type HomeState =
  | { status: "loading" }
  | { status: "ready"; data: SalyHomeData }
  | ({ status: "error" } & ErrorState);

const THEME_OPTIONS: ReadonlyArray<{ value: SalyTheme; label: string }> = [
  { value: "system", label: "Automático" },
  { value: "light", label: "Claro" },
  { value: "dark", label: "Oscuro" },
];

const ICON_PATHS: Record<SalyIconName, ReactNode> = {
  home: (
    <>
      <path d="M3 10.5 12 3l9 7.5" />
      <path d="M5 9.5V21h14V9.5" />
      <path d="M10 21v-6h4v6" />
    </>
  ),
  people: (
    <>
      <circle cx="9" cy="8" r="3.5" />
      <path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6" />
      <circle cx="17" cy="9" r="2.5" />
      <path d="M17.5 14c2.6.3 4 2 4 5" />
    </>
  ),
  advances: (
    <>
      <rect x="2" y="5" width="20" height="14" rx="2" />
      <path d="M2 10h20M6 15h4" />
    </>
  ),
  approvals: (
    <>
      <rect x="5" y="4" width="14" height="17" rx="2" />
      <path d="M9 4h6v3H9zM9 13l2 2 4-4" />
    </>
  ),
  payments: (
    <>
      <rect x="2" y="5" width="20" height="14" rx="2" />
      <path d="M2 10h20M6 15h4" />
    </>
  ),
  reports: (
    <>
      <path d="M6 3h8l4 4v14H6z" />
      <path d="M14 3v4h4M9 13h6M9 17h6" />
    </>
  ),
  upload: (
    <>
      <path d="M12 16V4M7 9l5-5 5 5" />
      <path d="M4 16v4h16v-4" />
    </>
  ),
  offboard: (
    <>
      <circle cx="9" cy="8" r="3.5" />
      <path d="M2.5 20c0-3.6 2.9-6 6.5-6s6.5 2.4 6.5 6M16 9h6" />
    </>
  ),
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  clipboard: (
    <>
      <rect x="5" y="4" width="14" height="17" rx="2" />
      <path d="M9 4h6v3H9zM9 13l2 2 4-4" />
    </>
  ),
  building: <path d="M5 21V4h9v17M14 9h5v12M2 21h20M8 8h2M8 12h2M8 16h2" />,
  "chevron-right": <path d="m9 6 6 6-6 6" />,
  "chevron-down": <path d="m6 9 6 6 6-6" />,
  "chevron-up": <path d="m18 15-6-6-6 6" />,
  whatsapp: (
    <>
      <path d="M3 21l1.6-4.8A8.5 8.5 0 1 1 8 19.5z" />
      <path d="M9 9c0 3 3 6 6 6l1-1.5-2-1-1 .8c-.8-.4-1.6-1.2-2-2l.8-1-1-2z" />
    </>
  ),
  collapse: (
    <>
      <rect x="3" y="4" width="18" height="16" rx="2" />
      <path d="M9 4v16M15 10l-2 2 2 2" />
    </>
  ),
  menu: <path d="M4 7h16M4 12h16M4 17h16" />,
};

function Icon({ name, size = 20 }: { name: SalyIconName; size?: number }) {
  return (
    <svg
      aria-hidden="true"
      focusable="false"
      viewBox="0 0 24 24"
      width={size}
      height={size}
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
      style={{ flex: "none" }}
    >
      {ICON_PATHS[name]}
    </svg>
  );
}

function statusKind(status: string): "done" | "pending" | "other" {
  const lower = status.toLowerCase();
  if (lower.startsWith("proces")) return "done";
  if (lower.startsWith("pend")) return "pending";
  return "other";
}

function Dialog({
  name,
  title,
  onClose,
  children,
}: {
  name: string;
  title: string;
  onClose: () => void;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  const titleId = `sh-dialog-${name}-title`;

  useEffect(() => {
    const opener = document.activeElement;
    panel.current?.focus();
    return () => {
      if (opener instanceof HTMLElement) opener.focus();
    };
  }, []);

  function keyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      onClose();
      return;
    }
    if (event.key !== "Tab") return;
    const focusable = panel.current?.querySelectorAll<HTMLElement>(
      'button:not([disabled]), select:not([disabled]), a[href], [tabindex="0"]',
    );
    if (!focusable || focusable.length === 0) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    const active = document.activeElement;
    // The panel itself holds the focus on open: Shift+Tab from it must wrap, not leave the dialog.
    if (event.shiftKey && (active === first || active === panel.current)) {
      event.preventDefault();
      last.focus();
    } else if (
      !event.shiftKey &&
      (active === last || !panel.current?.contains(active))
    ) {
      event.preventDefault();
      first.focus();
    }
  }

  return (
    <div className="sh-overlay" onMouseDown={onClose}>
      <div
        ref={panel}
        className="sh-dialog"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        tabIndex={-1}
        onKeyDown={keyDown}
        onMouseDown={(event) => event.stopPropagation()}
        {...el(name)}
      >
        <h2 id={titleId} className="sh-dialog-title" {...part(name, "TITLE")}>
          {title}
        </h2>
        {children}
        <div className="sh-dialog-footer">
          <button
            type="button"
            className="sh-btn sh-btn-primary"
            onClick={onClose}
            {...part(name, "CLOSE_ACTION")}
          >
            {x.close}
          </button>
        </div>
      </div>
    </div>
  );
}

function ThemeSelect({
  id,
  theme,
  onChange,
  className,
  name,
}: {
  id: string;
  theme: SalyTheme;
  onChange: (next: SalyTheme) => void;
  className: string;
  name: string;
}) {
  return (
    <select
      id={id}
      className={className}
      aria-label={x.profileTheme}
      value={theme}
      onChange={(event) => onChange(event.target.value as SalyTheme)}
      {...el(name)}
    >
      {THEME_OPTIONS.map((option) => (
        <option key={option.value} value={option.value}>
          {option.label}
        </option>
      ))}
    </select>
  );
}

function themeVariables(mode: "light" | "dark") {
  const v = h[mode];
  return `
      --sh-surface: ${v.surface};
      --sh-canvas: ${v.canvas};
      --sh-ink: ${v.ink};
      --sh-muted: ${v.muted};
      --sh-border: ${v.border};
      --sh-link: ${v.link};
      --sh-tint: ${v.tint};
      --sh-amber-bg: ${v.amberBg};
      --sh-amber: ${v.amber};
      --sh-avatar-bg: ${v.avatarBg};
      --sh-shadow: ${v.shadow};
      --sh-topbar: ${v.topbar};
      --sh-context-label: ${v.contextLabel};`;
}

const STYLES = `
  @font-face {
    font-family: Inter;
    src: url("${salyVisualTokens.font_file}") format("woff2");
    font-weight: 100 900;
    font-style: normal;
    font-display: swap;
  }
  body:has(.sh-root, .sh-boot) { margin: 0; }
  .sh-root, .sh-boot {${themeVariables("light")}
  }
  .sh-root[data-theme="dark"], .sh-boot[data-theme="dark"] {${themeVariables("dark")}
  }
  .sh-root {
    --sh-top: ${m.topbar_height}px;
    position: relative;
    display: flex;
    width: 100%;
    height: 100dvh;
    overflow: hidden;
    font-family: ${t.typography.type_family};
    font-size: ${sc.fontSize.p14};
    line-height: ${sc.line.p20};
    font-weight: ${sc.weight.w400};
    color: var(--sh-ink);
    background: var(--sh-canvas);
  }
  .sh-root *, .sh-root *::before, .sh-root *::after { box-sizing: border-box; }
  .sh-root[data-viewport="tablet"] { --sh-top: ${m.topbar_height_tablet}px; }
  .sh-root[data-viewport="mobile"] { --sh-top: ${m.topbar_height_mobile}px; }
  .sh-root a:focus-visible, .sh-root button:focus-visible, .sh-root select:focus-visible {
    outline: 2px solid var(--sh-link); outline-offset: 2px;
  }
  .sh-side a:focus-visible, .sh-side button:focus-visible, .sh-drawer a:focus-visible, .sh-drawer button:focus-visible,
  .sh-root[data-viewport="mobile"] .sh-topbar button:focus-visible { outline-color: #FFFFFF; }
  .sh-boot { min-height: 100dvh; padding: ${t.spacing.space_32}; background: var(--sh-canvas); color: var(--sh-ink); font-family: ${t.typography.type_family}; }
  .sh-boot-card { max-width: 460px; margin: 10vh auto 0; padding: ${t.spacing.space_24}; border: 1px solid var(--sh-border); border-radius: ${t.spacing.radius_12}; background: var(--sh-surface); }
  .sh-boot-card h1 { margin: 0 0 8px; font-size: ${sc.fontSize.p20}; line-height: ${sc.line.p28}; }
  .sh-boot-card p { margin: 0 0 16px; color: var(--sh-muted); }
  .sh-btn { display: inline-flex; align-items: center; justify-content: center; min-height: ${m.touch_target_mobile}px; padding: 0 16px; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p8}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; font-weight: ${sc.weight.w600}; text-align: center; text-decoration: none; cursor: pointer; }
  .sh-btn-primary { border-color: ${h.sidebar.activeBg}; background: ${h.sidebar.activeBg}; color: ${h.sidebar.activeText}; }
  .sh-btn:disabled { opacity: 0.6; cursor: default; }
  .sh-side { width: ${m.sidebar_width}px; flex: none; display: grid; grid-template-columns: minmax(0, 1fr); grid-template-rows: ${m.topbar_height}px minmax(0, 1fr); background: ${h.sidebar.bg}; }
  .sh-side[data-collapsed="true"] { width: ${m.sidebar_collapsed_width}px; }
  .sh-side-head { height: ${m.topbar_height}px; flex: none; display: flex; align-items: center; gap: ${sc.space.p10}; padding: 0 10px; }
  .sh-side[data-collapsed="true"] .sh-side-head { justify-content: center; padding: 0; }
  .sh-logo { display: block; flex: none; object-fit: contain; }
  .sh-header-context { margin: 0; padding-left: 8px; border-left: 1px solid ${h.sidebar.divider}; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w600}; letter-spacing: 0.1em; text-transform: uppercase; color: ${h.sidebar.headerContext}; white-space: nowrap; }
  .sh-nav { flex: 1; min-height: 0; display: flex; flex-direction: column; padding: 0 10px 8px; background: ${h.sidebar.bg}; color: ${h.sidebar.text}; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w400}; overflow-y: auto; }
  .sh-nav-label { margin: 0; padding: ${sc.space.p14} ${sc.space.p12} ${sc.space.p10}; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w400}; letter-spacing: 0.14em; text-transform: uppercase; color: ${h.sidebar.text}; }
  .sh-nav-label-top { padding: ${sc.space.p14} ${sc.space.p12} ${sc.space.p6}; text-transform: none; letter-spacing: 0; }
  .sh-nav-item { display: flex; align-items: center; gap: ${sc.space.p12}; width: 100%; min-height: ${m.touch_target_mobile}px; padding: 0 12px; margin: 0; border: 0; border-radius: ${sc.radius.p8}; background: transparent; color: ${h.sidebar.text}; font: inherit; font-weight: ${sc.weight.w600}; text-align: left; text-decoration: none; cursor: pointer; }
  .sh-nav-item:hover { background: ${h.sidebar.hover}; }
  .sh-nav-item[aria-current="page"] { background: ${h.sidebar.activeBg}; color: ${h.sidebar.activeText}; }
  .sh-nav-item.sh-plain { font-weight: ${sc.weight.w400}; }
  .sh-nav-spacer { flex: 1; }
  .sh-nav-divider { height: 1px; margin: 8px 0; background: ${h.sidebar.divider}; flex: none; }
  .sh-side[data-collapsed="true"] .sh-nav-item { justify-content: center; padding: 0; }
  .sh-side[data-collapsed="true"] .sh-nav-text, .sh-side[data-collapsed="true"] .sh-nav-label { display: none; }
  .sh-drawer { position: fixed; left: 0; top: var(--sh-top); bottom: 0; width: ${m.drawer_width}px; z-index: 31; padding: 0 12px 12px; }
  .sh-scrim { position: fixed; inset: var(--sh-top) 0 0 0; z-index: 30; background: ${h.scrim}; }
  .sh-main-col { flex: 1; min-width: 0; height: 100%; display: flex; flex-direction: column; }
  .sh-topbar { flex: none; height: ${m.topbar_height}px; display: flex; flex-direction: column; background: var(--sh-topbar); border-bottom: 1px solid var(--sh-border); color: var(--sh-ink); }
  .sh-top-row { flex: none; display: flex; align-items: center; gap: ${sc.space.p12}; padding: 0 22px; height: ${m.topbar_height - 1}px; }
  .sh-top-spacer { flex: 1; }
  .sh-ctx-icon { display: inline-flex; color: var(--sh-context-label); }
  .sh-ctx-group { display: flex; flex-direction: column; justify-content: center; min-width: 0; }
  .sh-ctx-label { margin: 0; font-size: ${sc.fontSize.p11}; line-height: ${sc.line.p14}; letter-spacing: 0.08em; text-transform: uppercase; color: var(--sh-context-label); }
  .sh-ctx-select { height: ${sc.size.p25}; max-width: 260px; padding: 0 2px; border: 0; border-radius: ${sc.radius.p4}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w600}; cursor: pointer; }
  .sh-ctx-divider { width: 1px; height: ${sc.size.p32}; background: var(--sh-border); }
  .sh-theme-select { width: ${sc.size.p105}; height: ${sc.size.p33}; padding: 0 6px; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p8}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w400}; cursor: pointer; }
  .sh-profile { display: inline-flex; align-items: center; gap: ${sc.space.p10}; height: ${sc.size.p38}; padding: 0 4px; border: 0; border-radius: ${sc.radius.p8}; background: transparent; color: var(--sh-ink); font: inherit; text-align: left; cursor: pointer; }
  .sh-avatar { flex: none; width: ${sc.size.p32}; height: ${sc.size.p32}; display: inline-flex; align-items: center; justify-content: center; border-radius: 50%; background: var(--sh-avatar-bg); color: var(--sh-link); font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w700}; }
  .sh-profile-name { display: block; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w700}; }
  .sh-profile-role { display: block; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; color: var(--sh-muted); }
  .sh-icon-btn { width: ${m.touch_target_mobile}px; height: ${m.touch_target_mobile}px; flex: none; display: inline-flex; align-items: center; justify-content: center; padding: 0; border: 0; border-radius: ${sc.radius.p8}; background: transparent; color: inherit; font: inherit; cursor: pointer; }
  .sh-root:not([data-viewport="desktop"]) .sh-profile { height: ${sc.size.p44}; padding: 0 6px; }
  .sh-top-second { flex: none; padding: 0 12px 7px; }
  .sh-ctx-button { display: flex; align-items: center; gap: ${sc.space.p8}; width: 100%; height: ${m.context_button_height}px; padding: 0 12px; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p8}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; text-align: left; cursor: pointer; }
  .sh-ctx-button-text { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .sh-ctx-button-corp { font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; color: var(--sh-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sh-ctx-button-scope { font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w600}; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .sh-root[data-viewport="tablet"] .sh-topbar { height: ${m.topbar_height_tablet}px; }
  .sh-root[data-viewport="tablet"] .sh-top-row { height: ${m.tablet_topbar_row}px; padding: 0 12px; }
  .sh-root[data-viewport="tablet"] .sh-theme-select { width: ${sc.size.p99}; height: ${sc.size.p44}; }
  .sh-root[data-viewport="mobile"] .sh-topbar { height: ${m.topbar_height_mobile}px; border-bottom: 0; background: ${h.sidebar.bg}; color: #FFFFFF; }
  .sh-root[data-viewport="mobile"] .sh-top-row { height: ${m.mobile_topbar_row}px; padding: 0 12px; gap: ${sc.space.p8}; }
  .sh-root[data-viewport="mobile"] .sh-top-second { padding: 0 12px 10px; }
  .sh-root[data-viewport="mobile"] .sh-ctx-button { border-radius: ${sc.radius.p9}; }
  .sh-root[data-viewport="mobile"] .sh-profile { color: #FFFFFF; }
  .sh-content { flex: 1; min-height: 0; overflow-x: hidden; overflow-y: auto; padding: ${sc.space.p16} ${m.content_padding_desktop}px 24px; background: var(--sh-canvas); }
  .sh-root[data-viewport="tablet"] .sh-content, .sh-root[data-viewport="mobile"] .sh-content { padding: ${sc.space.p16} ${m.content_padding_compact}px 24px; }
  .sh-root[data-viewport="mobile"] .sh-content { padding-bottom: 76px; }
  .sh-page { display: flex; flex-direction: column; gap: ${sc.space.p12}; }
  .sh-title { margin: 0; font-size: ${sc.fontSize.p22}; line-height: ${sc.line.p30}; font-weight: ${sc.weight.w700}; }
  .sh-title:focus { outline: none; }
  .sh-scope { margin: -8px 0 0; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; color: var(--sh-muted); }
  .sh-root[data-viewport="tablet"] .sh-scope { font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; }
  .sh-root[data-viewport="mobile"] .sh-scope { line-height: ${sc.line.p16}; }
  .sh-section { display: flex; flex-direction: column; gap: ${sc.space.p8}; }
  .sh-sec-head { display: flex; align-items: center; justify-content: space-between; gap: ${sc.space.p12}; }
  .sh-sec-title { margin: 0; font-size: ${sc.fontSize.p20}; line-height: ${sc.line.p28}; font-weight: ${sc.weight.w700}; }
  .sh-sec-hint { margin: 0; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; color: var(--sh-muted); }
  .sh-hint-row { display: flex; align-items: center; justify-content: flex-end; gap: ${sc.space.p8}; }
  .sh-link { display: inline-flex; align-items: center; gap: ${sc.space.p6}; min-height: ${sc.size.p32}; padding: 0 3px; border: 0; background: transparent; color: var(--sh-link); font: inherit; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w600}; text-decoration: none; white-space: nowrap; cursor: pointer; }
  .sh-root[data-viewport="mobile"] .sh-link { gap: ${sc.space.p4}; min-height: ${m.touch_target_mobile}px; padding: 0; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; }
  .sh-root[data-viewport="mobile"] .sh-link { justify-content: center; }
  .sh-root[data-viewport="mobile"] .sh-link-attention { min-width: ${m.link_width_attention_mobile}px; }
  .sh-root[data-viewport="mobile"] .sh-link-recent { min-width: ${m.link_width_recent_mobile}px; }
  .sh-card { background: var(--sh-surface); border: 1px solid var(--sh-border); border-radius: ${sc.radius.p12}; box-shadow: var(--sh-shadow); color: var(--sh-ink); text-decoration: none; }
  .sh-attn-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: ${m.card_gap}px; }
  .sh-root[data-viewport="tablet"] .sh-attn-grid { gap: ${sc.space.p10}; }
  .sh-root[data-viewport="mobile"] .sh-attn-grid { display: block; }
  .sh-attn-card { display: flex; align-items: center; gap: ${sc.space.p12}; height: ${m.attention_card_height}px; padding: 0 14px; }
  .sh-attn-icon { flex: none; width: ${sc.size.p40}; height: ${sc.size.p40}; display: inline-flex; align-items: center; justify-content: center; border-radius: ${sc.radius.p10}; background: var(--sh-amber-bg); color: var(--sh-amber); }
  .sh-attn-text { flex: 1; min-width: 0; display: flex; flex-direction: column; }
  .sh-attn-title { font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w700}; }
  .sh-attn-desc { font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; color: var(--sh-muted); }
  .sh-attn-count { font-size: ${sc.fontSize.p22}; line-height: ${sc.line.p28}; font-weight: ${sc.weight.w700}; color: var(--sh-amber); }
  .sh-chev { display: inline-flex; color: var(--sh-muted); flex: none; }
  .sh-toggle { display: flex; align-items: center; gap: ${sc.space.p8}; width: 100%; margin: 0; padding: 0 12px; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p10}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; font-weight: ${sc.weight.w700}; text-align: left; cursor: pointer; }
  .sh-toggle-label { flex: 1; min-width: 0; }
  .sh-attn-toggle { height: ${m.attention_toggle_height}px; }
  .sh-recent-toggle { height: ${m.touch_target_mobile}px; }
  .sh-pill { display: inline-flex; align-items: center; height: ${sc.size.p24}; padding: 0 10px; border-radius: ${sc.radius.p20}; background: var(--sh-amber-bg); color: var(--sh-amber); font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w600}; }
  .sh-panel { border: 1px solid var(--sh-border); border-radius: ${sc.radius.p12}; background: var(--sh-surface); overflow: hidden; }
  .sh-panel .sh-toggle { height: ${m.panel_toggle_height}px; border: 0; border-radius: 0; }
  .sh-panel .sh-attn-card { height: ${m.attention_panel_card_height}px; border: 0; border-top: 1px solid var(--sh-border); border-radius: 0; box-shadow: none; }
  .sh-panel .sh-attn-icon { width: ${sc.size.p30}; height: ${sc.size.p30}; }
  .sh-panel-foot { display: flex; justify-content: center; border-top: 1px solid var(--sh-border); }
  .sh-quick-grid { display: grid; grid-template-columns: repeat(6, minmax(0, 1fr)); gap: ${m.quick_gap}px; }
  .sh-root[data-viewport="tablet"] .sh-quick-grid { grid-template-columns: repeat(3, minmax(0, 1fr)); }
  .sh-root[data-viewport="mobile"] .sh-quick-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); gap: ${m.quick_gap_mobile}px; }
  .sh-quick { display: flex; align-items: center; gap: ${sc.space.p12}; height: ${m.quick_height}px; padding: 0 12px; }
  .sh-root[data-viewport="tablet"] .sh-quick { height: ${m.quick_height_tablet}px; }
  .sh-root[data-viewport="mobile"] .sh-quick { flex-direction: column; justify-content: center; gap: ${sc.space.p4}; height: ${m.quick_height_mobile}px; padding: 0 8px; text-align: center; }
  .sh-quick-icon { flex: none; width: ${sc.size.p32}; height: ${sc.size.p32}; display: inline-flex; align-items: center; justify-content: center; border-radius: ${sc.radius.p8}; background: var(--sh-tint); color: var(--sh-link); }
  .sh-root[data-viewport="mobile"] .sh-quick-icon { width: ${sc.size.p28}; height: ${sc.size.p28}; }
  .sh-quick-label { font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w700}; }
  .sh-quick-more { display: flex; align-items: center; justify-content: center; width: 100%; height: ${sc.size.p44}; padding: 0; border: 0; background: transparent; color: var(--sh-link); font: inherit; font-weight: ${sc.weight.w600}; cursor: pointer; }
  .sh-table-wrap { overflow: hidden; }
  .sh-table { width: 100%; border-collapse: collapse; table-layout: fixed; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; }
  .sh-table th { padding: ${sc.space.p10} ${sc.space.p12}; text-align: left; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w600}; color: var(--sh-muted); }
  .sh-table td { height: ${m.table_row_height}px; padding: 0 12px; border-top: 1px solid var(--sh-border); }
  .sh-table td:first-child { font-weight: ${sc.weight.w700}; }
  .sh-status { display: inline-flex; align-items: center; gap: ${sc.space.p6}; height: ${sc.size.p20}; padding: 0 8px; border-radius: ${sc.radius.p20}; background: var(--sh-tint); color: var(--sh-link); font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w600}; }
  .sh-status::before { content: ""; width: ${sc.size.p6}; height: ${sc.size.p6}; border-radius: 50%; background: currentColor; }
  .sh-status[data-kind="pending"] { background: var(--sh-amber-bg); color: var(--sh-amber); }
  .sh-status[data-kind="other"] { background: var(--sh-canvas); color: var(--sh-muted); }
  .sh-recent-list { margin: 0; padding: 0; list-style: none; }
  .sh-recent-item { display: grid; grid-template-columns: 1fr auto; align-items: center; gap: ${sc.space.p2} ${sc.space.p12}; padding: ${sc.space.p12}; border-top: 1px solid var(--sh-border); }
  .sh-recent-label { font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; color: var(--sh-muted); }
  .sh-recent-value { text-align: right; }
  .sh-state { margin: 0; padding: ${sc.space.p12} ${sc.space.p0}; color: var(--sh-muted); }
  .sh-error { display: flex; flex-direction: column; align-items: flex-start; gap: ${sc.space.p4}; padding: ${sc.space.p16}; }
  .sh-error h3 { margin: 0; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w700}; }
  .sh-error p { margin: 0; color: var(--sh-muted); }
  .sh-error small { color: var(--sh-muted); font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; }
  .sh-error-retry { display: inline-flex; align-items: center; min-height: ${m.touch_target_mobile}px; margin-top: 8px; padding: 0 16px; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p8}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; font-weight: ${sc.weight.w600}; cursor: pointer; }
  .sh-support-bar { position: fixed; left: 0; right: 0; bottom: 0; z-index: 20; height: ${m.support_bar_height}px; display: flex; align-items: center; justify-content: center; background: var(--sh-surface); border-top: 1px solid var(--sh-border); }
  .sh-support-btn { display: inline-flex; align-items: center; justify-content: center; gap: ${sc.space.p8}; width: ${m.support_button_width}px; height: ${m.touch_target_mobile}px; padding: 0; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p12}; background: var(--sh-surface); color: var(--sh-link); font: inherit; font-weight: ${sc.weight.w600}; cursor: pointer; }
  .sh-overlay { position: fixed; inset: 0; z-index: 50; display: flex; align-items: center; justify-content: center; padding: ${sc.space.p17}; background: ${h.scrim}; }
  .sh-dialog { width: ${m.dialog_width}px; max-width: 100%; max-height: 100%; overflow-y: auto; display: flex; flex-direction: column; gap: ${sc.space.p12}; padding: ${m.dialog_padding}px; border: 1px solid var(--sh-border); border-radius: ${m.dialog_radius}px; background: var(--sh-surface); color: var(--sh-ink); box-shadow: ${h.dialogShadow}; font-size: ${sc.fontSize.p14}; line-height: ${sc.line.p20}; font-weight: ${sc.weight.w400}; }
  .sh-dialog:focus { outline: none; }
  .sh-root[data-viewport="mobile"] .sh-dialog { width: 100%; max-width: ${m.dialog_width}px; padding: ${m.dialog_padding_mobile}px; }
  .sh-dialog-title { margin: 0; font-size: ${sc.fontSize.p20}; line-height: ${sc.line.p28}; font-weight: ${sc.weight.w700}; }
  .sh-dialog-text { margin: 0; color: var(--sh-muted); }
  .sh-field { display: flex; flex-direction: column; gap: ${sc.space.p4}; }
  .sh-field-label { font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w600}; color: var(--sh-ink); }
  .sh-select { width: 100%; height: ${sc.size.p37}; padding: 0 8px; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p8}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; font-size: ${sc.fontSize.p12}; line-height: ${sc.line.p16}; font-weight: ${sc.weight.w600}; cursor: pointer; }
  .sh-root[data-viewport="mobile"] .sh-select { height: ${sc.size.p44}; }
  .sh-dialog-row { display: flex; align-items: center; justify-content: space-between; width: 100%; height: ${sc.size.p44}; padding: 0 12px; border: 1px solid var(--sh-border); border-radius: ${sc.radius.p8}; background: var(--sh-surface); color: var(--sh-ink); font: inherit; font-weight: ${sc.weight.w600}; text-align: left; cursor: pointer; }
  .sh-dialog-row:disabled { opacity: 0.6; cursor: default; }
  .sh-dialog-rows { display: flex; flex-direction: column; gap: ${sc.space.p5}; }
  .sh-dialog-footer { display: flex; justify-content: flex-start; margin-top: 4px; }
`;

function SectionError({
  state,
  onRetry,
}: {
  state: ErrorState;
  onRetry: () => void;
}) {
  const info = salyHomeErrors[state.code];
  return (
    <div className="sh-card sh-error" role="alert" {...el("SECTION-ERROR")}>
      <h3>{info.title}</h3>
      <p>{info.message}</p>
      {state.traceCode ? (
        <small>Código de referencia: {state.traceCode}</small>
      ) : null}
      <button
        type="button"
        className="sh-error-retry"
        onClick={onRetry}
        {...el("SECTION-RETRY")}
      >
        {info.actionLabel}
      </button>
    </div>
  );
}

export default function SalyStartPage() {
  const { viewport, drawer, ready: viewportReady } = useSalyViewport();
  const [phase, setPhase] = useState<Phase>("checking");
  const [bootError, setBootError] = useState<ErrorState | null>(null);
  const [bootKey, setBootKey] = useState(0);
  const [context, setContext] = useState<SalyHomeContext | null>(null);
  const [scope, setScope] = useState<{
    corporation: string;
    company: string;
  } | null>(null);
  const [home, setHome] = useState<HomeState>({ status: "loading" });
  const [homeKey, setHomeKey] = useState(0);
  const [theme, setTheme] = useState<SalyTheme>("system");
  const [systemDark, setSystemDark] = useState(false);
  const [collapsed, setCollapsed] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [dialog, setDialog] = useState<DialogName>(null);
  const [attentionOpen, setAttentionOpen] = useState<boolean | null>(null);
  const [recentOpen, setRecentOpen] = useState<boolean | null>(null);
  const [quickExpanded, setQuickExpanded] = useState(false);
  const [draft, setDraft] = useState({
    corporation: "",
    company: SALY_ALL_COMPANIES,
  });
  const [referenceNote, setReferenceNote] = useState(false);
  const [leaving, setLeaving] = useState(false);
  const titleRef = useRef<HTMLHeadingElement>(null);
  const titleFocused = useRef(false);
  const menuRef = useRef<HTMLButtonElement>(null);

  const isDark = theme === "dark" || (theme === "system" && systemDark);

  useEffect(() => {
    let mounted = true;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const update = () => setSystemDark(media.matches);
    media.addEventListener("change", update);
    queueMicrotask(() => {
      if (!mounted) return;
      setTheme(salyStoredTheme());
      setCollapsed(salyStoredSidebarCollapsed());
      update();
    });
    return () => {
      mounted = false;
      media.removeEventListener("change", update);
    };
  }, []);

  useEffect(() => {
    let mounted = true;
    const token = salyStoredToken();
    if (!token) {
      window.location.replace(SALY_LOGIN_ROUTE);
      return;
    }
    void (async () => {
      const session = await salyCheckSession(token);
      if (!mounted) return;
      if (session.status === "rejected") {
        salyClearRejectedSession();
        setBootError({
          code: "SBX-SALY-HOME-E-SESSION-EXPIRED",
          traceCode: session.traceCode,
        });
        setPhase("expired");
        return;
      }
      if (session.status === "unavailable") {
        setBootError({
          code: "SBX-SALY-HOME-E-LOAD",
          traceCode: session.traceCode,
        });
        setPhase("error");
        return;
      }
      const result = await salyFetchContext(token);
      if (!mounted) return;
      if (!result.ok) {
        if (result.code === "SBX-SALY-HOME-E-SESSION-EXPIRED") {
          salyClearRejectedSession();
          setBootError({ code: result.code, traceCode: result.traceCode });
          setPhase("expired");
          return;
        }
        setBootError({ code: result.code, traceCode: result.traceCode });
        setPhase("error");
        return;
      }
      const stored = salyStoredScope();
      setContext(result.data);
      setScope(salyValidScope(result.data, stored.corporation, stored.company));
      setPhase("ready");
    })();
    return () => {
      mounted = false;
    };
  }, [bootKey]);

  // A rejected session shows its notice and then goes to the login (token already dropped).
  useEffect(() => {
    if (phase !== "expired") return;
    const timer = window.setTimeout(() => {
      window.location.replace(SALY_LOGIN_ROUTE);
    }, SESSION_NOTICE_MILLISECONDS);
    return () => window.clearTimeout(timer);
  }, [phase]);

  useEffect(() => {
    if (!context || !scope) return;
    let mounted = true;
    const token = salyStoredToken();
    if (!token) {
      window.location.replace(SALY_LOGIN_ROUTE);
      return;
    }
    queueMicrotask(() => {
      if (mounted) setHome({ status: "loading" });
    });
    void salyFetchHome(token, scope.corporation, scope.company).then(
      (result) => {
        if (!mounted) return;
        if (result.ok) {
          setHome({ status: "ready", data: result.data });
          return;
        }
        if (result.code === "SBX-SALY-HOME-E-SESSION-EXPIRED") {
          salyClearRejectedSession();
          setBootError({ code: result.code, traceCode: result.traceCode });
          setPhase("expired");
          return;
        }
        setHome({
          status: "error",
          code: result.code,
          traceCode: result.traceCode,
        });
      },
    );
    return () => {
      mounted = false;
    };
  }, [context, scope, homeKey]);

  useEffect(() => {
    if (phase !== "ready" || !viewportReady || titleFocused.current) return;
    titleFocused.current = true;
    titleRef.current?.focus({ preventScroll: true });
  }, [phase, viewportReady]);

  useEffect(() => {
    if (!drawer) queueMicrotask(() => setDrawerOpen(false));
  }, [drawer]);

  useEffect(() => {
    if (!drawerOpen) return;
    const onKey = (event: globalThis.KeyboardEvent) => {
      if (event.key === "Escape") {
        setDrawerOpen(false);
        menuRef.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawerOpen]);

  const changeTheme = useCallback((next: SalyTheme) => {
    setTheme(next);
    try {
      window.localStorage.setItem(SALY_THEME_KEY, next);
    } catch {
      // A browser with unavailable storage can still apply the selected theme.
    }
  }, []);

  function applyScope(corporation: string, company: string) {
    if (scope && scope.corporation === corporation && scope.company === company)
      return;
    // CLEAR_SCOPE_DATA, RECALC_MENU and GO_HOME: Home is the current page and the menu follows the context.
    setHome({ status: "loading" });
    setScope({ corporation, company });
    salyStoreScope(corporation, company);
    setDrawerOpen(false);
  }

  function toggleCollapsed() {
    const next = !collapsed;
    setCollapsed(next);
    salyStoreSidebarCollapsed(next);
  }

  function openDialog(name: Exclude<DialogName, null>) {
    if (name === "context" && scope) {
      setDraft({ corporation: scope.corporation, company: scope.company });
    }
    setReferenceNote(false);
    setDrawerOpen(false);
    setDialog(name);
  }

  async function closeSession() {
    if (leaving) return;
    setLeaving(true);
    const token = salyStoredToken();
    if (token) await salyLogout(token);
    window.location.replace(SALY_LOGIN_ROUTE);
  }

  function retryHome(code?: SalyHomeErrorCode) {
    if (code === "SBX-SALY-HOME-E-FORBIDDEN" && context) {
      const fallback = salyValidScope(context, null, null);
      setScope(fallback);
      salyStoreScope(fallback.corporation, fallback.company);
    }
    setHomeKey((key) => key + 1);
  }

  if (phase === "checking") {
    return (
      <main
        className="sh-boot"
        data-theme={isDark ? "dark" : "light"}
        aria-busy="true"
      >
        <style>{STYLES}</style>
        <p role="status" style={t.typography.type_body}>
          {x.checking}
        </p>
      </main>
    );
  }

  if (phase === "expired" || phase === "error") {
    const code: SalyHomeErrorCode =
      phase === "expired"
        ? "SBX-SALY-HOME-E-SESSION-EXPIRED"
        : (bootError?.code ?? "SBX-SALY-HOME-E-UNEXPECTED");
    const info = salyHomeErrors[code];
    return (
      <main className="sh-boot" data-theme={isDark ? "dark" : "light"}>
        <style>{STYLES}</style>
        <section
          className="sh-boot-card"
          role="alertdialog"
          aria-labelledby="sh-boot-title"
          aria-describedby="sh-boot-message"
        >
          <h1 id="sh-boot-title">{info.title}</h1>
          <p id="sh-boot-message">{info.message}</p>
          {bootError?.traceCode ? (
            <p>Código de referencia: {bootError.traceCode}</p>
          ) : null}
          {phase === "expired" ? (
            <a className="sh-btn sh-btn-primary" href={SALY_LOGIN_ROUTE}>
              {info.actionLabel}
            </a>
          ) : (
            <button
              type="button"
              className="sh-btn"
              onClick={() => {
                setBootError(null);
                setPhase("checking");
                setBootKey((key) => key + 1);
              }}
            >
              {info.actionLabel}
            </button>
          )}
        </section>
      </main>
    );
  }

  if (!context || !scope) return null;

  const permissions = context.permissions;
  const navItems = salyNavFor(permissions);
  const quickItems = salyQuickFor(permissions);
  const canReview = permissions.includes("review");
  const canSeeApprovals = permissions.includes("approvals");
  const canSeeHistory = permissions.includes("history");
  const canSeeHome = permissions.includes("home");
  const companies = salyCompaniesOf(context, scope.corporation);
  const corporationName =
    context.corporations.find((item) => item.code === scope.corporation)
      ?.name ?? "";
  const scopeLabel = salyScopeLabel(context, scope.corporation, scope.company);
  const loadedScopeLabel =
    home.status === "ready" ? home.data.scope.label : scopeLabel;
  const attentionIsOpen = attentionOpen ?? true;
  const recentIsOpen = recentOpen ?? viewport === "tablet";
  const visibleQuick =
    viewport === "mobile" && !quickExpanded
      ? quickItems.slice(0, SALY_QUICK_MOBILE_VISIBLE)
      : quickItems;
  const showQuickToggle =
    viewport === "mobile" && quickItems.length > SALY_QUICK_MOBILE_VISIBLE;
  const tasks = home.status === "ready" ? home.data.tasks : null;
  const recent = home.status === "ready" ? home.data.recent_operations : null;
  const totalPending = tasks
    ? tasks.reduce((sum, task) => sum + task.count, 0)
    : 0;
  const sidebarCollapsed = !drawer && collapsed;
  const initials = salyInitials(context.user_display_name);

  function renderLogo() {
    if (!drawer) {
      return sidebarCollapsed ? (
        <img
          className="sh-logo"
          src="/brand/saly/sbx-saly-logo-navy-square.png"
          alt="Saly"
          width={m.logo_square_width}
          height={m.logo_square_height}
          {...el("LOGO")}
        />
      ) : (
        <img
          className="sh-logo"
          src="/brand/saly/sbx-saly-logo-navy-wide.png"
          alt="Saly"
          width={m.logo_wide_width}
          height={m.logo_wide_height}
          {...el("LOGO")}
        />
      );
    }
    return viewport === "mobile" ? (
      <img
        className="sh-logo"
        src="/brand/saly/sbx-saly-logo-navy-wide.png"
        alt="Saly"
        width={m.logo_mobile_width}
        height={m.logo_mobile_height}
        {...el("LOGO")}
      />
    ) : (
      <img
        className="sh-logo"
        src="/brand/saly/sbx-saly-logo-navy-square.png"
        alt="Saly"
        width={m.logo_tablet_size}
        height={m.logo_tablet_size}
        style={{ borderRadius: t.spacing.radius_8 }}
        {...el("LOGO")}
      />
    );
  }

  const navigation = (
    <>
      {drawer ? (
        <p className="sh-nav-label sh-nav-label-top">{x.navigation}</p>
      ) : null}
      {drawer ? (
        <div className="sh-nav-divider" style={{ marginTop: 0 }} />
      ) : null}
      <p className="sh-nav-label">{x.workspace}</p>
      {navItems.map((item) => (
        <Link
          key={item.key}
          href={item.route}
          className="sh-nav-item"
          aria-current={item.key === "home" ? "page" : undefined}
          aria-label={sidebarCollapsed ? item.label : undefined}
          title={sidebarCollapsed ? item.label : undefined}
          onClick={() => setDrawerOpen(false)}
          {...el(item.element)}
        >
          <Icon name={item.icon} />
          <span className="sh-nav-text">{item.label}</span>
        </Link>
      ))}
      <div className="sh-nav-spacer" />
      <div className="sh-nav-divider" />
      <button
        type="button"
        className="sh-nav-item sh-plain"
        aria-label={sidebarCollapsed ? x.supportTitle : undefined}
        title={sidebarCollapsed ? x.supportTitle : undefined}
        onClick={() => openDialog("support")}
        {...el("SUPPORT")}
      >
        <Icon name="whatsapp" />
        <span className="sh-nav-text">{x.supportTitle}</span>
      </button>
      {!drawer ? (
        <button
          type="button"
          className="sh-nav-item"
          aria-label={collapsed ? x.menuExpand : x.menuCollapse}
          aria-expanded={!collapsed}
          title={collapsed ? x.menuExpand : x.menuCollapse}
          onClick={toggleCollapsed}
          {...el("SIDEBAR-COLLAPSE")}
        >
          <Icon name="collapse" />
          <span className="sh-nav-text">
            {collapsed ? x.menuExpand : x.menuCollapse}
          </span>
        </button>
      ) : null}
    </>
  );

  const themeSelectTop =
    viewport !== "mobile" ? (
      <ThemeSelect
        id="sh-theme-top"
        theme={theme}
        onChange={changeTheme}
        className="sh-theme-select"
        name="THEME-SELECTOR"
      />
    ) : null;

  const profileButton = (
    <button
      type="button"
      className="sh-profile"
      aria-label={`${x.profileTitle}: ${context.user_display_name}`}
      aria-haspopup="dialog"
      onClick={() => openDialog("profile")}
      {...el("PROFILE")}
    >
      <span className="sh-avatar" aria-hidden="true">
        {initials}
      </span>
      {!drawer ? (
        <span>
          <span className="sh-profile-name">{context.user_display_name}</span>
          <span className="sh-profile-role">
            {salyProfileLabel(context.profile)}
          </span>
        </span>
      ) : null}
    </button>
  );

  const topbar = (
    <header className="sh-topbar">
      <div className="sh-top-row">
        {drawer ? (
          <>
            <button
              ref={menuRef}
              type="button"
              className="sh-icon-btn"
              aria-label={x.menuOpen}
              aria-expanded={drawerOpen}
              onClick={() => setDrawerOpen((open) => !open)}
              {...el("MOBILE-MENU")}
            >
              <Icon name="menu" size={24} />
            </button>
            {renderLogo()}
            <div className="sh-top-spacer" />
            {themeSelectTop}
            {profileButton}
          </>
        ) : (
          <>
            <span className="sh-ctx-icon">
              <Icon name="building" size={24} />
            </span>
            <div className="sh-ctx-group">
              <label className="sh-ctx-label" htmlFor="sh-corporation">
                Corporación
              </label>
              <select
                id="sh-corporation"
                className="sh-ctx-select"
                value={scope.corporation}
                onChange={(event) =>
                  applyScope(event.target.value, SALY_ALL_COMPANIES)
                }
                {...el("CORPORATION-SELECTOR")}
              >
                {context.corporations.map((corporation) => (
                  <option key={corporation.code} value={corporation.code}>
                    {corporation.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="sh-ctx-divider" />
            <div className="sh-ctx-group">
              <label className="sh-ctx-label" htmlFor="sh-company">
                Empresa
              </label>
              <select
                id="sh-company"
                className="sh-ctx-select"
                value={scope.company}
                onChange={(event) =>
                  applyScope(scope.corporation, event.target.value)
                }
                {...el("COMPANY-SELECTOR")}
              >
                <option value={SALY_ALL_COMPANIES}>{x.allCompanies}</option>
                {companies.map((company) => (
                  <option key={company.code} value={company.code}>
                    {company.name}
                  </option>
                ))}
              </select>
            </div>
            <div className="sh-top-spacer" />
            {themeSelectTop}
            {profileButton}
          </>
        )}
      </div>
      {drawer ? (
        <div className="sh-top-second">
          <button
            type="button"
            className="sh-ctx-button"
            aria-label={x.contextButton}
            aria-haspopup="dialog"
            onClick={() => openDialog("context")}
            {...el("CONTEXT-BUTTON")}
          >
            <span className="sh-ctx-button-text">
              <span className="sh-ctx-button-corp">{corporationName}</span>
              <span className="sh-ctx-button-scope">{scopeLabel}</span>
            </span>
            <Icon name="chevron-right" />
          </button>
        </div>
      ) : null}
    </header>
  );

  const attentionCards = (tasks ?? []).map((task) => (
    <Link
      key={task.task_type}
      href="/saly-autorizaciones"
      className="sh-card sh-attn-card"
      {...el("ATTENTION-CARD")}
    >
      <span className="sh-attn-icon" aria-hidden="true">
        <Icon
          name={task.task_type === "LOAD_REQUESTS" ? "clock" : "clipboard"}
          size={viewport === "mobile" ? 18 : 22}
        />
      </span>
      <span className="sh-attn-text">
        <span className="sh-attn-title">{task.label}</span>
        <span className="sh-attn-desc">
          {canReview
            ? (salyTaskDescriptions[task.task_type] ?? "")
            : x.followUpOnly}
        </span>
      </span>
      <span className="sh-attn-count">{task.count}</span>
      <span className="sh-chev">
        <Icon name="chevron-right" size={16} />
      </span>
    </Link>
  ));

  const attentionBody =
    home.status === "loading" ? (
      <p className="sh-state" role="status">
        {x.loading}
      </p>
    ) : home.status === "error" ? (
      <SectionError state={home} onRetry={() => retryHome(home.code)} />
    ) : tasks && tasks.length === 0 ? (
      <p className="sh-state">{x.attentionEmpty}</p>
    ) : (
      <div className="sh-attn-grid">{attentionCards}</div>
    );

  const attentionLink = (
    <Link
      href="/saly-autorizaciones"
      className="sh-link sh-link-attention"
      {...el("ATTENTION-LINK")}
    >
      {x.attentionLink}
      <Icon name="chevron-right" size={14} />
    </Link>
  );

  const showAttentionLink =
    home.status === "ready" && !!tasks && tasks.length > 0;

  const attentionToggle = (
    <button
      type="button"
      className="sh-toggle sh-attn-toggle"
      aria-expanded={attentionIsOpen}
      onClick={() => setAttentionOpen(!attentionIsOpen)}
      {...el("ATTENTION-TOGGLE")}
    >
      <span className="sh-toggle-label">{x.attentionTitle}</span>
      {home.status === "ready" && totalPending > 0 ? (
        <span className="sh-pill" {...el("ATTENTION-COUNT")}>
          {totalPending} {x.pendingSuffix}
        </span>
      ) : null}
      <Icon name={attentionIsOpen ? "chevron-down" : "chevron-up"} size={18} />
    </button>
  );

  const attentionSection = canSeeApprovals ? (
    <section className="sh-section" aria-label={x.attentionTitle}>
      {viewport === "desktop" ? (
        <>
          <div className="sh-sec-head">
            <div>
              <h2 className="sh-sec-title" {...el("ATTENTION-HEADING")}>
                {x.attentionTitle}
              </h2>
              <p className="sh-sec-hint">{x.attentionHint}</p>
            </div>
            {showAttentionLink ? attentionLink : null}
          </div>
          {attentionBody}
        </>
      ) : viewport === "tablet" ? (
        <>
          {attentionToggle}
          {attentionIsOpen ? (
            <>
              <div className="sh-hint-row">
                <p className="sh-sec-hint">{x.attentionHint}</p>
                {showAttentionLink ? attentionLink : null}
              </div>
              {attentionBody}
            </>
          ) : null}
        </>
      ) : (
        <div className="sh-panel">
          {attentionToggle}
          {attentionIsOpen ? (
            <>
              {attentionBody}
              {showAttentionLink ? (
                <div className="sh-panel-foot">{attentionLink}</div>
              ) : null}
            </>
          ) : null}
        </div>
      )}
    </section>
  ) : null;

  const quickSection = (
    <section className="sh-section" aria-label={x.quickTitle}>
      <div>
        <h2 className="sh-sec-title" {...el("QUICK-HEADING")}>
          {x.quickTitle}
        </h2>
        <p className="sh-sec-hint">{x.quickHint}</p>
      </div>
      {quickItems.length === 0 ? (
        <p className="sh-state">{x.quickEmpty}</p>
      ) : (
        <div className="sh-quick-grid">
          {visibleQuick.map((item) => (
            <Link
              key={item.key}
              href={item.route}
              className="sh-card sh-quick"
              {...el(item.element)}
            >
              <span className="sh-quick-icon" aria-hidden="true">
                <Icon name={item.icon} size={viewport === "mobile" ? 16 : 18} />
              </span>
              <span className="sh-quick-label">{item.label}</span>
            </Link>
          ))}
        </div>
      )}
      {showQuickToggle ? (
        <button
          type="button"
          className="sh-quick-more"
          aria-expanded={quickExpanded}
          onClick={() => setQuickExpanded((open) => !open)}
          {...el("QUICK-TOGGLE")}
        >
          {quickExpanded ? x.quickLess : x.quickMore}
        </button>
      ) : null}
    </section>
  );

  const recentLink = (
    <Link
      href="/saly-historial"
      className="sh-link sh-link-recent"
      {...el("RECENT-LINK")}
    >
      {x.recentLink}
      <Icon name="chevron-right" size={14} />
    </Link>
  );

  const recentTable =
    viewport === "mobile" ? (
      <div {...el("RECENT-TABLE")}>
        <ul className="sh-recent-list">
          {(recent ?? []).map((operation, index) => (
            <li
              className="sh-recent-item"
              key={`${operation.company_code}-${operation.operation_date}-${index}`}
            >
              <span className="sh-recent-label">Empresa</span>
              <strong className="sh-recent-value">
                {operation.company_name}
              </strong>
              <span className="sh-recent-label">Operación</span>
              <span className="sh-recent-value">{operation.label}</span>
              <span className="sh-recent-label">Fecha</span>
              <span className="sh-recent-value">
                {salyFormatDate(operation.operation_date)}
              </span>
              <span className="sh-recent-label">Estado</span>
              <span className="sh-recent-value">
                <span
                  className="sh-status"
                  data-kind={statusKind(operation.status)}
                >
                  {operation.status}
                </span>
              </span>
            </li>
          ))}
        </ul>
      </div>
    ) : (
      <div className="sh-card sh-table-wrap" {...el("RECENT-TABLE")}>
        <table className="sh-table">
          <colgroup>
            <col style={{ width: "23%" }} />
            <col style={{ width: "34%" }} />
            <col style={{ width: "15%" }} />
            <col style={{ width: "28%" }} />
          </colgroup>
          <thead>
            <tr>
              <th scope="col">Empresa</th>
              <th scope="col">Operación</th>
              <th scope="col">Fecha</th>
              <th scope="col">Estado</th>
            </tr>
          </thead>
          <tbody>
            {(recent ?? []).map((operation, index) => (
              <tr
                key={`${operation.company_code}-${operation.operation_date}-${index}`}
              >
                <td>{operation.company_name}</td>
                <td>{operation.label}</td>
                <td>{salyFormatDate(operation.operation_date)}</td>
                <td>
                  <span
                    className="sh-status"
                    data-kind={statusKind(operation.status)}
                  >
                    {operation.status}
                  </span>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    );

  const recentBody =
    home.status === "loading" ? (
      <p className="sh-state" role="status">
        {x.loading}
      </p>
    ) : home.status === "error" ? (
      <SectionError state={home} onRetry={() => retryHome(home.code)} />
    ) : recent && recent.length === 0 ? (
      <p className="sh-state">{x.recentEmpty}</p>
    ) : (
      recentTable
    );

  const showRecentLink =
    home.status === "ready" && !!recent && recent.length > 0;

  const recentToggle = (
    <button
      type="button"
      className="sh-toggle sh-recent-toggle"
      aria-expanded={recentIsOpen}
      onClick={() => setRecentOpen(!recentIsOpen)}
      {...el("RECENT-TOGGLE")}
    >
      <span className="sh-toggle-label">{x.recentTitle}</span>
      <Icon name={recentIsOpen ? "chevron-down" : "chevron-up"} size={18} />
    </button>
  );

  const recentSection = canSeeHistory ? (
    <section className="sh-section" aria-label={x.recentTitle}>
      {viewport === "desktop" ? (
        <>
          <div className="sh-sec-head">
            <div>
              <h2 className="sh-sec-title" {...el("RECENT-HEADING")}>
                {x.recentTitle}
              </h2>
              <p className="sh-sec-hint">{x.recentHint}</p>
            </div>
            {showRecentLink ? recentLink : null}
          </div>
          {recentBody}
        </>
      ) : viewport === "tablet" ? (
        <>
          {recentToggle}
          {recentIsOpen ? (
            <>
              <div className="sh-hint-row">
                <p className="sh-sec-hint">{x.recentHint}</p>
                {showRecentLink ? recentLink : null}
              </div>
              {recentBody}
            </>
          ) : null}
        </>
      ) : (
        <div className="sh-panel">
          {recentToggle}
          {recentIsOpen ? (
            <>
              {recentBody}
              {showRecentLink ? (
                <div className="sh-panel-foot">{recentLink}</div>
              ) : null}
            </>
          ) : null}
        </div>
      )}
    </section>
  ) : null;

  const contextDialog =
    dialog === "context" ? (
      <Dialog
        name="CONTEXT-DIALOG"
        title={x.contextTitle}
        onClose={() => setDialog(null)}
      >
        <p className="sh-dialog-text" {...el("CONTEXT-DIALOG-NOTE")}>
          {x.contextNote}
        </p>
        <div className="sh-field">
          <label className="sh-field-label" htmlFor="sh-dialog-corporation">
            Corporación
          </label>
          <select
            id="sh-dialog-corporation"
            className="sh-select"
            value={draft.corporation}
            onChange={(event) =>
              setDraft({
                corporation: event.target.value,
                company: SALY_ALL_COMPANIES,
              })
            }
            {...el("CONTEXT-DIALOG-CORPORATION")}
          >
            {context.corporations.map((corporation) => (
              <option key={corporation.code} value={corporation.code}>
                {corporation.name}
              </option>
            ))}
          </select>
        </div>
        <div className="sh-field">
          <label className="sh-field-label" htmlFor="sh-dialog-company">
            Empresa
          </label>
          <select
            id="sh-dialog-company"
            className="sh-select"
            value={draft.company}
            onChange={(event) =>
              setDraft({ ...draft, company: event.target.value })
            }
            {...el("CONTEXT-DIALOG-COMPANY")}
          >
            <option value={SALY_ALL_COMPANIES}>{x.allCompanies}</option>
            {salyCompaniesOf(context, draft.corporation).map((company) => (
              <option key={company.code} value={company.code}>
                {company.name}
              </option>
            ))}
          </select>
        </div>
        <button
          type="button"
          className="sh-btn sh-btn-primary"
          onClick={() => {
            applyScope(draft.corporation, draft.company);
            setDialog(null);
          }}
          {...el("CONTEXT-APPLY")}
        >
          {x.contextApply}
        </button>
      </Dialog>
    ) : null;

  const profileDialog =
    dialog === "profile" ? (
      <Dialog
        name="PROFILE-DIALOG"
        title={x.profileTitle}
        onClose={() => setDialog(null)}
      >
        <p className="sh-dialog-text">{x.profileHint}</p>
        <div className="sh-field">
          <label className="sh-field-label" htmlFor="sh-theme-profile">
            {x.profileTheme}
          </label>
          <ThemeSelect
            id="sh-theme-profile"
            theme={theme}
            onChange={changeTheme}
            className="sh-select"
            name="PROFILE-THEME-SELECTOR"
          />
        </div>
        <div className="sh-dialog-rows">
          <button
            type="button"
            className="sh-dialog-row"
            onClick={() => setReferenceNote(true)}
            {...el("PROFILE-CHANGE-PASSWORD")}
          >
            {x.profileChangeCredential}
            <Icon name="chevron-right" size={16} />
          </button>
          <button
            type="button"
            className="sh-dialog-row"
            disabled={leaving}
            onClick={() => void closeSession()}
            {...el("PROFILE-LOGOUT")}
          >
            {x.profileLogout}
            <Icon name="chevron-right" size={16} />
          </button>
          <button
            type="button"
            className="sh-dialog-row"
            onClick={() => setReferenceNote(true)}
            {...el("PROFILE-LOGOUT-ALL")}
          >
            {x.profileLogoutAll}
            <Icon name="chevron-right" size={16} />
          </button>
        </div>
        <p className="sh-dialog-text" role="status">
          {x.profileNote}
          {referenceNote ? ` ${x.referenceAction}` : ""}
        </p>
      </Dialog>
    ) : null;

  const supportDialog =
    dialog === "support" ? (
      <Dialog
        name="SUPPORT"
        title={x.supportTitle}
        onClose={() => setDialog(null)}
      >
        <p className="sh-dialog-text">{x.supportMessage}</p>
      </Dialog>
    ) : null;

  return (
    <div
      className="sh-root"
      data-theme={isDark ? "dark" : "light"}
      data-mode={theme}
      data-viewport={viewportReady ? viewport : "desktop"}
      {...el("LAYOUT")}
    >
      <style>{STYLES}</style>
      {!drawer ? (
        <aside className="sh-side" data-collapsed={sidebarCollapsed}>
          <div className="sh-side-head">
            {renderLogo()}
            {!sidebarCollapsed ? (
              <p className="sh-header-context" {...el("HEADER-CONTEXT")}>
                Empresas
              </p>
            ) : null}
          </div>
          <nav className="sh-nav" aria-label={x.workspace} {...el("SIDEBAR")}>
            {navigation}
          </nav>
        </aside>
      ) : null}
      <div className="sh-main-col">
        {topbar}
        <main className="sh-content" aria-busy={home.status === "loading"}>
          <div className="sh-page">
            <h1
              ref={titleRef}
              tabIndex={-1}
              className="sh-title"
              {...el("HEADING")}
            >
              {x.title}
            </h1>
            <p className="sh-scope" {...el("SCOPE-LABEL")}>
              {viewport === "mobile"
                ? x.scopeMobile
                : `${loadedScopeLabel} · ${x.scopeSuffix}`}
            </p>
            {canSeeHome ? (
              <>
                {attentionSection}
                {quickSection}
                {recentSection}
              </>
            ) : (
              <div className="sh-card sh-error" role="alert">
                <h3>{salyHomeErrors["SBX-SALY-HOME-E-FORBIDDEN"].title}</h3>
                <p>{x.forbidden}</p>
              </div>
            )}
          </div>
        </main>
      </div>
      {drawer && drawerOpen ? (
        <>
          <div
            className="sh-scrim"
            onClick={() => setDrawerOpen(false)}
            aria-hidden="true"
          />
          <nav
            className="sh-nav sh-drawer"
            aria-label={x.workspace}
            {...el("SIDEBAR")}
          >
            {navigation}
          </nav>
        </>
      ) : null}
      {viewport === "mobile" && !drawerOpen && dialog === null ? (
        <div className="sh-support-bar">
          <button
            type="button"
            className="sh-support-btn"
            onClick={() => openDialog("support")}
            {...el("SUPPORT-WHATSAPP")}
          >
            <Icon name="whatsapp" size={18} />
            {x.supportWhatsapp}
          </button>
        </div>
      ) : null}
      {contextDialog}
      {profileDialog}
      {supportDialog}
    </div>
  );
}
