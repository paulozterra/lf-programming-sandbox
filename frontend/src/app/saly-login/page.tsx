"use client";

import Link from "next/link";
import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  SALY_HOME_ROUTE,
  SALY_RECOVERY_ROUTE,
  SALY_SESSION_KEY,
  SALY_THEME_KEY,
  salyAuthenticate,
  salyClearRejectedSession,
  salyErrorCatalog,
  salyRequestedRoute,
  salyStoredTheme,
  salyTokens,
  salyVisualTokens,
  salyValidateSession,
  type SalyErrorCode,
  type SalyTheme,
} from "@/lib/sbx-saly-login";

const t = salyTokens;
const v = salyVisualTokens;
const EMAIL_REQUIRED = "Ingresa tu correo electrónico.";
const EMAIL_INVALID = "Ingresa un correo electrónico válido.";
const PASSWORD_REQUIRED = "Ingresa tu contraseña.";
const SUPPORT_TITLE = "¿Necesitas ayuda?";
const SUPPORT_MESSAGE = "El canal oficial de soporte se publicará pronto.";
const SUPPORT_NOTE = "No compartas códigos ni contraseñas.";

type SalyIconName = "mail" | "lock" | "eye" | "eye-off" | "warning" | "info";

function SalyIcon({ name }: { name: SalyIconName }) {
  return (
    <svg
      aria-hidden="true"
      viewBox="0 0 24 24"
      width={t.spacing.space_24}
      height={t.spacing.space_24}
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {name === "mail" && (
        <>
          <rect x="2" y="4" width="20" height="16" rx="2" />
          <path d="m2 7 10 7 10-7" />
        </>
      )}
      {name === "lock" && (
        <>
          <rect x="4" y="10" width="16" height="12" rx="2" />
          <path d="M8 10V7a4 4 0 0 1 8 0v3M12 15v2" />
        </>
      )}
      {name === "eye" && (
        <>
          <path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z" />
          <circle cx="12" cy="12" r="3" />
        </>
      )}
      {name === "eye-off" && (
        <>
          <path d="m3 3 18 18M10.6 5.1A11 11 0 0 1 12 5c6 0 10 7 10 7a14 14 0 0 1-3 3.7M6.3 6.3C3.6 8.2 2 12 2 12s4 7 10 7c1.2 0 2.4-.3 3.5-.8" />
        </>
      )}
      {name === "warning" && (
        <>
          <path d="M12 3 2 21h20L12 3Z" />
          <path d="M12 9v5M12 18h.01" />
        </>
      )}
      {name === "info" && (
        <>
          <circle cx="12" cy="12" r="10" />
          <path d="M12 11v6M12 7h.01" />
        </>
      )}
    </svg>
  );
}

function validSalyEmail(value: string): boolean {
  const email = value.trim();
  if (!email || /\s/.test(email)) return false;
  const parts = email.split("@");
  if (parts.length !== 2 || !parts[0] || !parts[1]) return false;
  const domain = parts[1].split(".");
  return domain.length >= 2 && domain.every(Boolean);
}

function salyEmailMessage(value: string): string {
  if (!value.trim()) return EMAIL_REQUIRED;
  return validSalyEmail(value) ? "" : EMAIL_INVALID;
}

function salyPasswordMessage(value: string): string {
  return value.length ? "" : PASSWORD_REQUIRED;
}

export default function SalyLoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [capsLock, setCapsLock] = useState(false);
  const [pending, setPending] = useState(false);
  const [checkingSession, setCheckingSession] = useState(true);
  const [emailError, setEmailError] = useState("");
  const [passwordError, setPasswordError] = useState("");
  const [serverError, setServerError] = useState<{ code: SalyErrorCode; traceCode?: string } | null>(null);
  const [showSupport, setShowSupport] = useState(false);
  const [theme, setTheme] = useState<SalyTheme>("system");
  const [systemDark, setSystemDark] = useState(false);
  const [mobileView, setMobileView] = useState(false);

  const inFlight = useRef(false);
  const passwordRef = useRef<HTMLInputElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const dialogRef = useRef<HTMLDivElement>(null);
  const activeDialog = Boolean(serverError) || showSupport;
  const isDark = theme === "dark" || (theme === "system" && systemDark);
  const errorDetails = serverError ? salyErrorCatalog[serverError.code] : null;

  useEffect(() => {
    let mounted = true;
    const media = window.matchMedia("(prefers-color-scheme: dark)");
    const updateSystem = () => setSystemDark(media.matches);
    media.addEventListener("change", updateSystem);
    queueMicrotask(() => {
      if (!mounted) return;
      setTheme(salyStoredTheme());
      updateSystem();
    });
    return () => {
      mounted = false;
      media.removeEventListener("change", updateSystem);
    };
  }, []);

  useEffect(() => {
    const media = window.matchMedia(`(max-width: ${t.viewport.mobileMax}px)`);
    const updateView = () => setMobileView(media.matches);
    media.addEventListener("change", updateView);
    queueMicrotask(updateView);
    return () => media.removeEventListener("change", updateView);
  }, []);

  useEffect(() => {
    let mounted = true;
    const token = window.sessionStorage.getItem(SALY_SESSION_KEY);
    if (!token) {
      queueMicrotask(() => {
        if (mounted) setCheckingSession(false);
      });
    } else {
      void salyValidateSession(token).then((status) => {
        if (!mounted) return;
        if (status === "valid") {
          window.location.replace(SALY_HOME_ROUTE);
          return;
        }
        if (status === "rejected") salyClearRejectedSession();
        setCheckingSession(false);
      });
    }
    return () => {
      mounted = false;
    };
  }, []);

  useEffect(() => {
    if (activeDialog) dialogRef.current?.focus();
  }, [activeDialog]);

  function changeTheme(next: SalyTheme) {
    setTheme(next);
    try {
      window.localStorage.setItem(SALY_THEME_KEY, next);
    } catch {
      // A browser with unavailable storage can still apply the selected theme.
    }
  }

  function closeDialog() {
    setServerError(null);
    setShowSupport(false);
    window.requestAnimationFrame(() => passwordRef.current?.focus());
  }

  function dialogKeyDown(event: KeyboardEvent<HTMLDivElement>) {
    if (event.key === "Escape") {
      event.preventDefault();
      closeDialog();
    }
    if (event.key === "Tab") {
      const focusable = dialogRef.current?.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], [tabindex="0"]',
      );
      if (!focusable?.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialogRef.current)) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current) return;
    const emailMessage = salyEmailMessage(email);
    const passwordMessage = salyPasswordMessage(password);
    setEmailError(emailMessage);
    setPasswordError(passwordMessage);
    setServerError(null);
    if (emailMessage || passwordMessage) {
      if (emailMessage) emailRef.current?.focus();
      else passwordRef.current?.focus();
      return;
    }

    inFlight.current = true;
    setPending(true);
    try {
      const result = await salyAuthenticate(email, password);
      if (result.ok) {
        window.sessionStorage.setItem(SALY_SESSION_KEY, result.data.session_token);
        window.location.assign(salyRequestedRoute(window.location.search));
      } else {
        setPassword("");
        setServerError({ code: result.code, traceCode: result.traceCode });
      }
    } catch {
      setPassword("");
      setServerError({ code: "SBX-SALY-LOGIN-E-NETWORK" });
    } finally {
      setPending(false);
      inFlight.current = false;
    }
  }

  const logoSrc = theme === "system" ? t.logo.light.src : isDark ? t.logo.dark.src : t.logo.light.src;
  // Dark rules are written once and used for the chosen dark theme and, before the first effect, for a dark system.
  const darkRules = (scope: string) => `
        ${scope} {
          --saly-page: ${t.dark.saly_page};
          --saly-canvas: ${t.dark.saly_canvas};
          --saly-ink: ${t.dark.saly_ink};
          --saly-muted: ${t.dark.saly_muted};
          --saly-border: ${t.dark.saly_border};
          --saly-field: ${t.dark.saly_field};
          --saly-link: ${t.dark.saly_link};
          --saly-input-text: ${t.dark.saly_ink};
          --saly-card-shadow: ${v.shadow_dark};
          --saly-error: ${t.dark.saly_error};
          --saly-error-bg: ${t.dark.saly_error_bg};
          --saly-warning: ${t.dark.saly_warning};
          --saly-warning-bg: ${t.dark.saly_warning_bg};
        }
        @media (max-width: ${t.viewport.tabletMax}px) {
          ${scope} .saly-brand-copy { width: ${v.tablet_copy_width_dark}px; }
        }
        @media (max-width: ${t.viewport.mobileMax}px) {
          ${scope} .saly-mobile-brand .saly-logo {
            width: ${v.mobile_logo_dark_width}px; height: ${v.mobile_logo_dark_height}px; border-radius: ${t.spacing.radius_8};
            color: ${t.dark.saly_link};
          }
        }`;

  return (
    <main className="saly-page" data-theme={isDark ? "dark" : "light"} data-mode={theme}>
      <style>{`
        @font-face {
          font-family: Inter;
          src: url("${v.font_file}") format("woff2");
          font-weight: 100 900;
          font-style: normal;
          font-display: swap;
        }
        body:has(.saly-page) { margin: 0; }
        .saly-page {
          --saly-page: ${t.light.saly_page};
          --saly-canvas: ${t.light.saly_canvas};
          --saly-ink: ${t.light.saly_ink};
          --saly-muted: ${t.light.saly_muted};
          --saly-border: ${t.light.saly_border};
          --saly-field: ${t.light.saly_page};
          --saly-cta: ${t.light.saly_cta};
          --saly-cta-text: ${t.light.saly_cta_text};
          --saly-link: ${t.light.saly_cta};
          --saly-input-text: ${t.light.saly_muted};
          --saly-card-shadow: ${v.shadow_light};
          --saly-error: ${t.light.saly_error};
          --saly-error-bg: ${t.light.saly_error_bg};
          --saly-warning: ${t.light.saly_warning};
          --saly-warning-bg: ${t.light.saly_warning_bg};
          --saly-space-4: ${t.spacing.space_4};
          --saly-space-8: ${t.spacing.space_8};
          --saly-space-12: ${t.spacing.space_12};
          --saly-space-16: ${t.spacing.space_16};
          --saly-space-24: ${t.spacing.space_24};
          --saly-space-32: ${t.spacing.space_32};
          --saly-radius: ${t.spacing.radius_12};
          --saly-radius-field: ${v.radius_field};
          --saly-radius-cta: ${v.radius_cta};
          --saly-radius-select: ${v.radius_select};
          --saly-radius-card: ${v.radius_card};
          --saly-control-min: ${t.spacing.control_size_min};
          box-sizing: border-box;
          min-height: 100dvh;
          font-family: ${t.typography.type_family};
          color: var(--saly-ink);
          background: var(--saly-page);
          display: flex;
          flex-direction: column;
        }
        ${darkRules('.saly-page[data-theme="dark"]')}
        @media (prefers-color-scheme: dark) {
          ${darkRules('.saly-page[data-mode="system"]')}
        }
        .saly-page *, .saly-page *::before, .saly-page *::after { box-sizing: border-box; }
        .saly-status { position: absolute; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
        .saly-shell {
          min-height: 100dvh; display: grid; grid-template-columns: ${v.desktop_brand_width}px 1fr;
          align-items: center; background-color: ${v.layout_bg};
          background-image: linear-gradient(${v.veil_angle}, ${v.veil_from}, ${v.veil_to});
        }
        .saly-mobile-brand { display: none; }
        .saly-brand-panel {
          align-self: stretch; padding: ${v.desktop_brand_padding}px; color: ${v.brand_text};
          display: flex; flex-direction: column; justify-content: space-between; gap: var(--saly-space-24);
        }
        .saly-logo {
          display: block; width: ${v.logo_width}px; height: ${v.logo_height}px; object-fit: contain;
          color: ${v.brand_context}; font-weight: 400;
          -webkit-mask-image: url("${t.logo.light.src}"); mask-image: url("${t.logo.light.src}");
          -webkit-mask-repeat: no-repeat; mask-repeat: no-repeat;
          -webkit-mask-size: ${v.mask_width}px ${v.mask_height}px; mask-size: ${v.mask_width}px ${v.mask_height}px;
          -webkit-mask-position: ${v.mask_x}px ${v.mask_y}px; mask-position: ${v.mask_x}px ${v.mask_y}px;
        }
        .saly-brand-text { display: flex; flex-direction: column; gap: var(--saly-space-16); }
        .saly-header-context { margin: 0; font-size: 18px; font-weight: 600; color: ${v.brand_context}; }
        .saly-brand-copy {
          margin: 0; width: ${v.desktop_copy_width}px; max-width: none;
          font-size: ${v.copy_size}px; line-height: ${v.copy_line}px; font-weight: 650; color: ${v.brand_text};
        }
        .saly-form-column { display: flex; flex-direction: column; gap: ${v.card_gap}px; }
        .saly-card {
          width: ${v.desktop_card_width}px; margin-inline: auto; padding: ${v.desktop_card_padding}px;
          display: flex; flex-direction: column; gap: ${v.card_gap}px;
          background: var(--saly-page); border: ${v.desktop_card_border}px solid var(--saly-border);
          border-radius: var(--saly-radius-card); box-shadow: var(--saly-card-shadow);
        }
        .saly-theme-row { display: flex; flex-direction: column; align-items: flex-end; gap: var(--saly-space-8); }
        .saly-heading { margin: 0; font-size: 32px; line-height: 38.4px; font-weight: 700; }
        .saly-subtitle { margin: 0; color: var(--saly-muted); font-size: 16px; line-height: 24px; }
        .saly-form { display: flex; flex-direction: column; gap: ${v.card_gap}px; width: 100%; }
        .saly-field-group { display: flex; flex-direction: column; gap: var(--saly-space-8); }
        .saly-field-wrap { position: relative; display: flex; align-items: center; }
        .saly-field-icon {
          position: absolute; left: var(--saly-space-12); display: flex; align-items: center; justify-content: center;
          width: ${v.icon_size}px; height: ${v.icon_size}px; color: var(--saly-input-text);
          font-size: 14px; font-weight: 400; pointer-events: none;
        }
        .saly-field-icon svg { width: ${v.icon_size}px; height: ${v.icon_size}px; }
        .saly-input, .saly-select {
          min-height: var(--saly-control-min); width: 100%;
          border: var(--saly-space-4) solid var(--saly-border);
          border-radius: var(--saly-radius-field); background: var(--saly-field); color: var(--saly-input-text);
          padding: var(--saly-space-12); font: inherit; font-size: 14px; font-weight: 400;
        }
        .saly-input { height: ${v.field_height}px; padding-inline-start: calc(var(--saly-space-12) * 4); }
        .saly-input[type="password"], .saly-password-input { padding-inline-end: calc(var(--saly-space-12) * 5); }
        .saly-select-wrap {
          display: flex; height: ${v.select_height}px; border: 1px solid var(--saly-border);
          border-radius: var(--saly-radius-select); background: var(--saly-field); color: var(--saly-ink);
          font-size: 12px; font-weight: 400;
        }
        .saly-select {
          width: auto; min-width: var(--saly-control-min); min-height: 0; height: 100%; border: 0;
          border-radius: var(--saly-radius-select); background: transparent; color: inherit; font: inherit;
          padding: 0 var(--saly-space-8);
        }
        .saly-select:focus-visible { outline-offset: calc(var(--saly-space-4) * -1); }
        .saly-visibility {
          position: absolute; right: var(--saly-space-4); display: grid; place-items: center;
          min-width: var(--saly-control-min); min-height: var(--saly-control-min);
          background: transparent; color: var(--saly-muted); border: none; border-radius: var(--saly-radius);
          cursor: pointer; font-size: 14px; font-weight: 400;
        }
        .saly-focus:focus-visible { outline: var(--saly-space-4) solid var(--saly-link); outline-offset: var(--saly-space-4); }
        .saly-input[aria-invalid="true"] { border-color: var(--saly-error); }
        .saly-message { display: flex; align-items: center; gap: var(--saly-space-8); margin: 0; }
        .saly-recovery {
          height: ${v.recovery_height}px; display: flex; align-items: center; justify-content: flex-end;
          color: var(--saly-link); font-size: 14px; font-weight: 500;
        }
        .saly-cta {
          width: 100%; min-height: var(--saly-control-min); height: ${v.cta_height}px; padding: var(--saly-space-12);
          background: var(--saly-cta); color: var(--saly-cta-text); font-size: 16px; font-weight: 600;
          border: none; border-radius: var(--saly-radius-cta); cursor: pointer; font-family: inherit;
        }
        .saly-cta:disabled { cursor: wait; opacity: 0.7; }
        .saly-link {
          color: var(--saly-link); text-decoration: underline; display: inline-flex; align-items: center;
          min-height: var(--saly-control-min); font-size: 14px; font-weight: 500;
        }
        .saly-recovery .saly-link { margin-block: calc((${v.recovery_height}px - var(--saly-control-min)) / 2); }
        .saly-text-button {
          font: inherit; border: 0; background: transparent; padding: var(--saly-space-12);
          min-height: var(--saly-control-min); color: var(--saly-link); cursor: pointer;
          text-decoration: underline;
        }
        .saly-support { width: 100%; color: var(--saly-muted); font-size: 14px; line-height: 20px; font-weight: 400; }
        .saly-footer {
          display: flex; flex-wrap: wrap; align-items: center; justify-content: center;
          gap: var(--saly-space-8) var(--saly-space-16); padding-top: var(--saly-space-12);
          border-top: 1px solid var(--saly-border);
        }
        .saly-footer .saly-text-button {
          position: relative; min-height: 0; height: ${v.legal_height}px; padding: 6px var(--saly-space-8);
          color: var(--saly-muted); font-size: 12px; line-height: 16px; font-weight: 400;
        }
        .saly-footer .saly-text-button::after { content: ""; position: absolute; inset: -8px -4px; }
        .saly-footer-copy { flex-basis: 100%; text-align: center; color: var(--saly-muted); }
        .saly-overlay {
          position: fixed; inset: 0; z-index: 10; background: var(--saly-canvas);
          display: flex; justify-content: center; align-items: center; padding: var(--saly-space-24);
        }
        .saly-dialog {
          background: var(--saly-page); border: var(--saly-space-4) solid var(--saly-border);
          border-radius: var(--saly-radius); padding: var(--saly-space-32);
          width: 100%; max-width: 60ch; display: flex; flex-direction: column; gap: var(--saly-space-16);
        }
        .saly-dialog:focus { outline: var(--saly-space-4) solid var(--saly-link); }
        @media (max-width: ${t.viewport.tabletMax}px) {
          .saly-shell { grid-template-columns: ${v.tablet_brand_width}px 1fr; }
          .saly-brand-panel { padding: ${v.tablet_brand_padding}px; }
          .saly-brand-copy { width: ${v.tablet_copy_width_light}px; font-size: ${v.tablet_copy_size}px; line-height: ${v.tablet_copy_line}px; }
          .saly-card { width: ${v.tablet_card_width}px; padding: ${v.tablet_card_padding}px; border-width: 1px; }
        }
        @media (max-width: ${t.viewport.mobileMax}px) {
          .saly-shell { display: flex; flex-direction: column; align-items: stretch; background: none; }
          .saly-brand-panel { display: none; }
          .saly-mobile-brand {
            display: flex; align-items: center; gap: var(--saly-space-12);
            padding: ${v.mobile_padding}px ${v.mobile_padding}px 0;
          }
          .saly-mobile-brand .saly-logo {
            -webkit-mask-image: none; mask-image: none; width: ${v.mobile_logo_light_width}px; height: ${v.mobile_logo_light_height}px;
            color: ${t.light.saly_cta}; font-weight: 600;
          }
          .saly-card {
            flex: 1; width: auto; margin: 0; padding: ${v.mobile_padding}px; gap: ${v.mobile_gap}px; background: none;
            border: 0; border-radius: 0; box-shadow: none;
          }
          .saly-form-column, .saly-form { gap: ${v.mobile_gap}px; }
          .saly-heading { font-size: 28px; line-height: 34px; }
        }
        @media (forced-colors: active) {
          .saly-input, .saly-cta, .saly-dialog { border: var(--saly-space-4) solid ButtonText; }
          .saly-focus:focus-visible { outline-color: Highlight; }
        }
        @media (prefers-reduced-motion: reduce) { .saly-page * { transition: none !important; animation: none !important; } }
      `}</style>
      <div className="saly-shell" data-sbx-el="SBX-SALY-LOGIN-EL-LAYOUT">
        <aside className="saly-brand-panel" aria-label="Saly Empresas">
          <img
            className="saly-logo"
            data-sbx-el={mobileView ? undefined : "SBX-SALY-LOGIN-EL-LOGO"}
            src={t.logo.dark.src}
            alt="Saly"
          />
          <div className="saly-brand-text">
            <strong className="saly-header-context" data-sbx-el="SBX-SALY-LOGIN-EL-HEADER-CONTEXT">Empresas</strong>
            <p className="saly-brand-copy" data-sbx-el="SBX-SALY-LOGIN-EL-BRAND-COPY">
              Beneficios financieros para tu equipo, en un solo lugar.
            </p>
          </div>
        </aside>
        <div className="saly-mobile-brand">
          <picture>
            {theme === "system" && <source media="(prefers-color-scheme: dark)" srcSet={t.logo.dark.src} />}
            <img
              className="saly-logo"
              data-sbx-el={mobileView ? "SBX-SALY-LOGIN-EL-LOGO" : undefined}
              src={logoSrc}
              alt="Saly"
            />
          </picture>
          <strong style={t.typography.type_card}>Empresas</strong>
        </div>
        <div className="saly-card">
        <section className="saly-form-column" aria-label="Iniciar sesión">
          <div className="saly-theme-row">
            <label htmlFor="saly-theme" style={t.typography.type_label}>Apariencia</label>
            <div className="saly-select-wrap" data-sbx-el="SBX-SALY-LOGIN-EL-THEME-SELECTOR">
              <select
                className="saly-select saly-focus"
                id="saly-theme"
                value={theme}
                onChange={(event) => changeTheme(event.target.value as SalyTheme)}
              >
                <option value="system">Automático</option>
                <option value="light">Claro</option>
                <option value="dark">Oscuro</option>
              </select>
            </div>
          </div>
          <header>
            <h1 className="saly-heading" data-sbx-el="SBX-SALY-LOGIN-EL-HEADING">Iniciar sesión</h1>
            <p className="saly-subtitle" data-sbx-el="SBX-SALY-LOGIN-EL-SUBTITLE">
              Accede al portal de Saly Empresas.
            </p>
          </header>
          {!checkingSession && (
            <form className="saly-form" noValidate onSubmit={(event) => void submit(event)}>
              <div className="saly-field-group">
                <label htmlFor="saly-email" style={t.typography.type_label}>Correo electrónico</label>
                <div className="saly-field-wrap">
                  <span className="saly-field-icon" data-sbx-el="SBX-SALY-LOGIN-EL-CREDENTIAL-ICONS"><SalyIcon name="mail" /></span>
                  <input
                    ref={emailRef}
                    className="saly-input saly-focus"
                    data-sbx-el="SBX-SALY-LOGIN-EL-EMAIL"
                    id="saly-email"
                    name="email"
                    type="email"
                    autoComplete="username"
                    placeholder="usuario@empresa.com"
                    required
                    disabled={pending}
                    value={email}
                    aria-invalid={Boolean(emailError)}
                    aria-describedby={emailError ? "saly-email-error" : undefined}
                    onBlur={(event) => {
                      if (!inFlight.current) setEmailError(salyEmailMessage(event.target.value));
                    }}
                    onChange={(event) => {
                      setEmail(event.target.value);
                      setEmailError("");
                    }}
                  />
                </div>
                {emailError && (
                  <p className="saly-message" id="saly-email-error" role="alert" style={{ ...t.typography.type_secondary, color: "var(--saly-error)" }}>
                    <SalyIcon name="warning" /> {emailError}
                  </p>
                )}
              </div>
              <div className="saly-field-group">
                <label htmlFor="saly-password" style={t.typography.type_label}>Contraseña</label>
                <div className="saly-field-wrap">
                  <span className="saly-field-icon"><SalyIcon name="lock" /></span>
                  <input
                    ref={passwordRef}
                    className="saly-input saly-password-input saly-focus"
                    data-sbx-el="SBX-SALY-LOGIN-EL-PASSWORD"
                    id="saly-password"
                    name="password"
                    type={showPassword ? "text" : "password"}
                    autoComplete="current-password"
                    placeholder="Ingresa tu contraseña"
                    required
                    disabled={pending}
                    value={password}
                    aria-invalid={Boolean(passwordError)}
                    aria-describedby={
                      [passwordError ? "saly-password-error" : "", capsLock ? "saly-caps-note" : ""]
                        .filter(Boolean)
                        .join(" ") || undefined
                    }
                    onKeyDown={(event) => setCapsLock(event.getModifierState("CapsLock"))}
                    onKeyUp={(event) => setCapsLock(event.getModifierState("CapsLock"))}
                    onBlur={(event) => {
                      setCapsLock(false);
                      if (!inFlight.current) setPasswordError(salyPasswordMessage(event.target.value));
                    }}
                    onChange={(event) => {
                      setPassword(event.target.value);
                      setPasswordError("");
                    }}
                  />
                  <button
                    type="button"
                    className="saly-visibility saly-focus"
                    data-sbx-el="SBX-SALY-LOGIN-EL-PASSWORD-VISIBILITY"
                    aria-label={showPassword ? "Ocultar contraseña" : "Mostrar contraseña"}
                    aria-pressed={showPassword}
                    disabled={pending}
                    onClick={() => setShowPassword((previous) => !previous)}
                  >
                    <SalyIcon name={showPassword ? "eye-off" : "eye"} />
                  </button>
                </div>
                {passwordError && (
                  <p className="saly-message" id="saly-password-error" role="alert" style={{ ...t.typography.type_secondary, color: "var(--saly-error)" }}>
                    <SalyIcon name="warning" /> {passwordError}
                  </p>
                )}
                {capsLock && (
                  <p className="saly-message" id="saly-caps-note" data-sbx-el="SBX-SALY-LOGIN-EL-CAPS-NOTE" role="status" style={{ ...t.typography.type_caption, color: "var(--saly-warning)" }}>
                    <SalyIcon name="warning" /> Tienes activado Bloq Mayús.
                  </p>
                )}
                <div className="saly-recovery" data-sbx-el="SBX-SALY-LOGIN-EL-RECOVERY-LINK">
                  <Link className="saly-link saly-focus" href={SALY_RECOVERY_ROUTE}>
                    ¿Olvidaste tu contraseña?
                  </Link>
                </div>
              </div>
              <button type="submit" className="saly-cta saly-focus" data-sbx-el="SBX-SALY-LOGIN-EL-SUBMIT" disabled={pending} aria-busy={pending}>
                {pending ? "Ingresando…" : "Ingresar"}
              </button>
              <span className="saly-status" role="status" aria-live="polite">
                {pending ? "Ingresando…" : ""}
              </span>
            </form>
          )}
          <button type="button" className="saly-text-button saly-support saly-focus" data-sbx-el="SBX-SALY-LOGIN-EL-SUPPORT" onClick={() => setShowSupport(true)}>
            Contactar a soporte
          </button>
        </section>
        <footer className="saly-footer">
          <button type="button" className="saly-text-button saly-focus" data-sbx-el="SBX-SALY-LOGIN-EL-TERMS">
            Términos y condiciones
          </button>
          <button type="button" className="saly-text-button saly-focus" data-sbx-el="SBX-SALY-LOGIN-EL-PRIVACY">
            Política de privacidad
          </button>
          <span className="saly-footer-copy" data-sbx-el="SBX-SALY-LOGIN-EL-FOOTER-COPY" style={t.typography.type_caption}>
            © 2026 Saly · Todos los derechos reservados
          </span>
        </footer>
        </div>
      </div>
      {activeDialog && (
        <div className="saly-overlay">
          <div
            ref={dialogRef}
            className="saly-dialog"
            data-sbx-el="SBX-SALY-LOGIN-EL-ERROR-DIALOG"
            role="alertdialog"
            aria-modal="true"
            aria-labelledby="saly-dialog-heading"
            aria-describedby="saly-dialog-message"
            tabIndex={-1}
            onKeyDown={dialogKeyDown}
          >
            <div className="saly-message" style={{ color: serverError ? "var(--saly-error)" : "var(--saly-link)" }}>
              <SalyIcon name={serverError ? "warning" : "info"} />
              <h2 id="saly-dialog-heading" style={{ ...t.typography.type_card, margin: 0 }}>
                {errorDetails?.title ?? SUPPORT_TITLE}
              </h2>
            </div>
            <p id="saly-dialog-message" style={{ ...t.typography.type_body, margin: 0 }}>
              {errorDetails?.message ?? SUPPORT_MESSAGE}
            </p>
            {errorDetails?.suggestedAction && <p style={{ ...t.typography.type_secondary, margin: 0 }}>{errorDetails.suggestedAction}</p>}
            {showSupport && <p style={{ ...t.typography.type_secondary, margin: 0 }}>{SUPPORT_NOTE}</p>}
            {serverError?.traceCode && (
              <p style={{ ...t.typography.type_secondary, margin: 0 }}>
                Código de referencia: <strong>{serverError.traceCode}</strong>
              </p>
            )}
            {serverError?.code === "SBX-SALY-LOGIN-E-CREDENTIALS" && (
              <Link className="saly-link saly-focus" href={SALY_RECOVERY_ROUTE} style={t.typography.type_secondary}>
                ¿Olvidaste tu contraseña?
              </Link>
            )}
            <button className="saly-cta saly-focus" type="button" onClick={closeDialog} style={t.typography.type_label}>
              {errorDetails?.actionLabel ?? "Entendido"}
            </button>
          </div>
        </div>
      )}
    </main>
  );
}
