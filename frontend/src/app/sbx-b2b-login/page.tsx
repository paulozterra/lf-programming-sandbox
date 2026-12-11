"use client";

import { useRef, useState, type CSSProperties, type FormEvent } from "react";
import Image from "next/image";
import { authenticate, errorCatalog, returnPath, SESSION_KEY, tokens, type ErrorCode } from "@/lib/sbx-b2b-login";

const t = tokens;
const emailMessage = "Ingresa un correo electrónico válido. Ejemplo: usuario@empresa.com";
const passwordMessage = "Ingresa tu contraseña.";

function validEmail(emailValue: string): boolean {
  const email = emailValue.trim();
  if (!email || email.length > 254 || /\s/.test(email) || email.includes("..")) return false;
  const parts = email.split("@");
  if (parts.length !== 2 || !parts[0] || parts[0].startsWith(".") || parts[0].endsWith(".")) return false;
  const labels = parts[1].split(".");
  return labels.length >= 2 && labels.every((label) => Boolean(label) && !label.startsWith("-") && !label.endsWith("-"));
}

type IconName = "Mail" | "LockKeyhole" | "Eye" | "EyeOff";
function Icon({ name }: { name: IconName }) {
  return (
    <svg aria-hidden="true" viewBox="0 0 24 24" width={t.sbx_credential_icon_size} height={t.sbx_credential_icon_size} fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
      {name === "Mail" && <><rect x="2" y="4" width="20" height="16" rx="2" /><path d="m22 7-10 6L2 7" /></>}
      {name === "LockKeyhole" && <><rect x="4" y="10" width="16" height="12" rx="2" /><path d="M8 10V7a4 4 0 0 1 8 0v3M12 15v2" /></>}
      {name === "Eye" && <><path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12Z" /><circle cx="12" cy="12" r="3" /></>}
      {name === "EyeOff" && <><path d="m3 3 18 18M10.6 5.1A11 11 0 0 1 12 5c6 0 10 7 10 7a14 14 0 0 1-3 3.7M6.3 6.3C3.6 8.2 2 12 2 12s4 7 10 7c1.2 0 2.4-.3 3.5-.8" /></>}
    </svg>
  );
}
const inputStyle: CSSProperties = {
  boxSizing: "border-box", width: t.layout_fill, background: t.card_surface, color: t.navy_core,
  border: `${t.sbx_border_width} solid ${t.border_soft}`, borderRadius: t.radius_12,
  padding: `${t.space_16} ${t.space_48}`, font: "inherit",
};
const linkStyle: CSSProperties = {
  color: t.blue_brand_accent, textDecoration: "underline", ...t.text_body_small,
};

export default function SbxB2bLoginPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [visible, setVisible] = useState(false);
  const [pending, setPending] = useState(false);
  const [emailError, setEmailError] = useState(false);
  const [passwordError, setPasswordError] = useState(false);
  const [error, setError] = useState<{ code: ErrorCode; traceCode?: string } | null>(null);
  const inFlight = useRef(false);
  const formRef = useRef<HTMLFormElement>(null);
  const emailRef = useRef<HTMLInputElement>(null);
  const submitRef = useRef<HTMLButtonElement>(null);
  const supportRef = useRef<HTMLAnchorElement>(null);
  const traceRef = useRef<HTMLSpanElement>(null);

  function actOnError() {
    if (!error || inFlight.current) return;
    switch (errorCatalog[error.code].action) {
      case "REVIEW_CREDENTIALS":
        emailRef.current?.focus();
        break;
      case "RETRY_LATER":
        submitRef.current?.focus();
        break;
      case "RETRY":
        formRef.current?.requestSubmit();
        break;
      case "SUPPORT_REFERENCE": {
        const reference = traceRef.current;
        if (!reference) {
          supportRef.current?.focus();
          break;
        }
        reference.focus();
        const selection = window.getSelection();
        if (selection) {
          const range = document.createRange();
          range.selectNodeContents(reference);
          selection.removeAllRanges();
          selection.addRange(range);
        }
        break;
      }
    }
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (inFlight.current) return;
    const badEmail = !validEmail(email);
    const badPassword = password.length === 0;
    setEmailError(badEmail);
    setPasswordError(badPassword);
    setError(null);
    if (badEmail || badPassword) return;
    inFlight.current = true;
    setPending(true);
    try {
      const result = await authenticate(email.trim(), password);
      if (result.ok) {
        window.sessionStorage.setItem(SESSION_KEY, result.success.token);
        window.location.assign(returnPath(window.location.search));
      } else {
        setError({ code: result.code, traceCode: result.traceCode });
      }
    } finally {
      setPending(false);
      inFlight.current = false;
    }
  }

  const currentError = error ? errorCatalog[error.code] : null;
  return (
    <main className="sbx-b2b-page" style={{ minHeight: t.layout_viewport_height, display: "flex", flexDirection: "column", boxSizing: "border-box",
      background: t.warm_surface, color: t.navy_core, fontFamily: t.font_family_base }}>
      <style>{`
        body:has(.sbx-b2b-page) { margin: ${t.layout_zero}; }
        .sbx-b2b-page { container-type: inline-size; position: relative; overflow: hidden; }
        .sbx-b2b-header, .sbx-b2b-shell, .sbx-b2b-footer {
          margin-inline: ${t.sbx_page_padding_x.desktop};
          position: relative;
          z-index: 1;
        }
        .sbx-b2b-header {
          display: flex; align-items: center; justify-content: space-between;
          padding-top: ${t.space_24};
        }
        .sbx-b2b-brand { display: block; width: auto; height: ${t.sbx_brand_logo_height.desktop}; }
        .sbx-b2b-context { text-align: end; }
        .sbx-b2b-watermark {
          position: absolute; top: ${t.layout_center}; left: ${t.layout_zero};
          width: auto; height: ${t.sbx_watermark_height};
          transform: translate(calc(${t.sbx_watermark_width} - ${t.layout_fill}), -${t.layout_center});
          opacity: ${t.sbx_watermark_opacity}; pointer-events: none;
        }
        .sbx-b2b-shell {
          flex: 1; display: flex; justify-content: flex-end; align-items: flex-start;
          padding-top: ${t.sbx_main_offset_top.desktop};
          padding-bottom: ${t.space_24};
        }
        .sbx-b2b-form {
          width: ${t.layout_fill}; max-width: ${t.sbx_auth_form_max_width};
          margin-inline-end: calc(${t.sbx_auth_form_inset_end_desktop} - ${t.sbx_page_padding_x.desktop});
        }
        .sbx-b2b-field, .sbx-b2b-submit {
          box-sizing: border-box; min-height: ${t.sbx_control_height.desktop};
        }
        .sbx-b2b-field { height: ${t.sbx_control_height.desktop}; }
        .sbx-b2b-footer {
          box-sizing: border-box; display: flex; align-items: center; justify-content: flex-start;
          flex-wrap: wrap; gap: ${t.space_32}; min-height: ${t.sbx_footer_height.desktop};
          border-top: ${t.sbx_border_width} solid ${t.border_soft};
        }
        .sbx-b2b-focus:focus-visible { outline: ${t.space_4} solid ${t.blue_brand_accent}; outline-offset: ${t.space_4}; }
        .sbx-b2b-submit:hover:not(:disabled) { background: ${t.green_action_hover} !important; }
        .sbx-b2b-submit:disabled { cursor: wait; }
        @container (max-width: ${t.sbx_viewport_tablet_max}) {
          .sbx-b2b-header, .sbx-b2b-shell, .sbx-b2b-footer { margin-inline: ${t.sbx_page_padding_x.tablet}; }
          .sbx-b2b-brand { height: ${t.sbx_brand_logo_height.tablet}; }
          .sbx-b2b-watermark { left: -${t.space_48}; transform: translateY(-${t.layout_center}); }
          .sbx-b2b-shell { justify-content: center; padding-top: ${t.sbx_main_offset_top.tablet}; }
          .sbx-b2b-form { width: ${t.sbx_auth_form_width_tablet_ratio}; margin-inline-end: ${t.layout_zero}; }
          .sbx-b2b-field, .sbx-b2b-submit { min-height: ${t.sbx_control_height.tablet}; }
          .sbx-b2b-field { height: ${t.sbx_control_height.tablet}; }
          .sbx-b2b-footer { min-height: ${t.sbx_footer_height.tablet}; }
        }
        @container (max-width: ${t.sbx_viewport_mobile_max}) {
          .sbx-b2b-header, .sbx-b2b-shell, .sbx-b2b-footer { margin-inline: ${t.sbx_page_padding_x.mobile}; }
          .sbx-b2b-brand { height: ${t.sbx_brand_logo_height.mobile}; }
          .sbx-b2b-context span { display: block; }
          .sbx-b2b-watermark { display: none; }
          .sbx-b2b-shell { padding-top: ${t.sbx_main_offset_top.mobile}; }
          .sbx-b2b-form { width: ${t.layout_fill}; max-width: ${t.layout_fill}; }
          .sbx-b2b-field, .sbx-b2b-submit { min-height: ${t.sbx_control_height.mobile}; }
          .sbx-b2b-field { height: ${t.sbx_control_height.mobile}; }
          .sbx-b2b-footer {
            min-height: ${t.sbx_footer_height.mobile}; justify-content: center;
            gap: ${t.space_12}; align-content: center;
          }
          .sbx-b2b-footer a {
            font-size: ${t.text_disclaimer.fontSize} !important;
            line-height: ${t.text_disclaimer.lineHeight} !important;
          }
        }
        @media (forced-colors: active) {
          .sbx-b2b-focus:focus-visible { outline-color: Highlight; }
          .sbx-b2b-submit, .sbx-b2b-field { border: ${t.sbx_border_width} solid ButtonText !important; }
        }
        @media (prefers-reduced-motion: reduce) {
          .sbx-b2b-form * { transition: none !important; animation: none !important; }
        }
      `}</style>
      <header className="sbx-b2b-header">
        <Image className="sbx-b2b-brand" {...t.sbx_logo_asset} alt="Libertad Financiera" unoptimized priority />
        <strong className="sbx-b2b-context" style={t.text_card_title}>Backoffice <span>Empresa</span></strong>
      </header>
      <Image className="sbx-b2b-watermark" {...t.sbx_watermark_asset} alt="" aria-hidden="true" unoptimized />
      <section className="sbx-b2b-shell" aria-label="Iniciar sesión">
        <form ref={formRef} className="sbx-b2b-form" onSubmit={(event) => void submit(event)} noValidate>
          <h1 style={{ ...t.text_section_h2, margin: `${t.layout_zero} ${t.layout_zero} ${t.space_40}` }}>Iniciar sesión</h1>
          <div style={{ marginBottom: t.space_32 }}>
            <label htmlFor="sbx-email" style={{ display: "block", marginBottom: t.space_12, ...t.text_label }}>
              Correo electrónico
            </label>
            <div style={{ position: "relative" }}>
              <span aria-hidden="true" style={{ position: "absolute", left: t.space_16, top: t.layout_center, transform: `translateY(-${t.layout_center})`, color: t.navy_muted }}>
                <Icon name="Mail" />
              </span>
              <input className="sbx-b2b-field sbx-b2b-focus" ref={emailRef} id="sbx-email" type="email" name="email"
                autoComplete="username" placeholder="ejemplo@empresa.com" maxLength={254} required
                value={email} disabled={pending} aria-invalid={emailError} aria-describedby={emailError ? "sbx-email-error" : undefined}
                onChange={(event) => { if (!inFlight.current) { setEmail(event.target.value); setEmailError(false); if (error?.code === "SBX-B2B-E-CREDENTIALS") setError(null); } }} style={inputStyle} />
            </div>
            {emailError && <p role="alert" id="sbx-email-error" style={{ color: t.error_text, ...t.text_body_small }}>{emailMessage}</p>}
          </div>
          <div>
            <label htmlFor="sbx-password" style={{ display: "block", marginBottom: t.space_12, ...t.text_label }}>
              Contraseña
            </label>
            <div style={{ position: "relative" }}>
              <span aria-hidden="true" style={{ position: "absolute", top: t.layout_center, transform: `translateY(-${t.layout_center})`, left: t.space_16, color: t.navy_muted }}>
                <Icon name="LockKeyhole" />
              </span>
              <input className="sbx-b2b-field sbx-b2b-focus" id="sbx-password" name="password" required
                type={visible ? "text" : "password"} autoComplete="current-password"
                placeholder="Ingresa tu contraseña" value={password} disabled={pending}
                aria-invalid={passwordError} aria-describedby={passwordError ? "sbx-password-error" : undefined}
                onChange={(event) => { if (!inFlight.current) { setPassword(event.target.value); setPasswordError(false); if (error?.code === "SBX-B2B-E-CREDENTIALS") setError(null); } }} style={inputStyle} />
              <button type="button" className="sbx-b2b-focus" aria-label={visible ? "Ocultar contraseña" : "Mostrar contraseña"}
                aria-pressed={visible} disabled={pending} onClick={() => { if (!inFlight.current) setVisible((wasVisible) => !wasVisible); }}
                style={{ position: "absolute", right: t.space_8, top: t.layout_center, transform: `translateY(-${t.layout_center})`, minHeight: t.space_48, minWidth: t.space_48,
                  background: "transparent", border: t.layout_zero, color: t.navy_muted, cursor: "pointer" }}>
                <Icon name={visible ? "EyeOff" : "Eye"} />
              </button>
            </div>
            {passwordError && <p role="alert" id="sbx-password-error" style={{ color: t.error_text, ...t.text_body_small }}>{passwordMessage}</p>}
            <div style={{ marginTop: t.space_24, textAlign: "right" }}>
              <a className="sbx-b2b-focus" href="#" style={linkStyle} onClick={(event) => event.preventDefault()}>
                ¿Olvidaste tu contraseña?
              </a>
            </div>
          </div>
          {currentError && <div role="alert" style={{ ...t.text_body_small, background: t.error_bg, color: t.error_text,
            borderRadius: t.radius_12, padding: t.space_16, marginTop: t.space_24 }}>
            <strong>{currentError.title}</strong>
            <p>{currentError.message}</p>
            <p>{currentError.suggestedAction}</p>
            {error?.traceCode && (
              <p>
                Código de referencia:{" "}
                <span ref={traceRef} tabIndex={-1} className="sbx-b2b-focus">{error.traceCode}</span>
              </p>
            )}
            <button type="button" className="sbx-b2b-focus" onClick={actOnError} disabled={pending}
              style={{ ...t.text_button, color: t.error_text, background: "transparent",
                border: `${t.sbx_border_width} solid ${t.error_text}`, borderRadius: t.radius_12,
                minHeight: t.space_48, padding: t.space_12, cursor: "pointer" }}>
              {currentError.actionLabel}
            </button>
          </div>}
          <button ref={submitRef} className="sbx-b2b-submit sbx-b2b-focus" type="submit" disabled={pending} aria-busy={pending}
            style={{ display: "block", width: t.layout_fill, marginTop: t.space_24, padding: t.space_16,
              border: t.layout_zero, borderRadius: t.radius_12, background: t.green_action,
              color: t.card_surface, cursor: "pointer", ...t.text_button }}>
            {pending ? "Procesando…" : "Acceder"}
          </button>
          <span role="status" aria-live="polite" style={{ ...t.text_body_small, color: t.navy_muted }}>
            {pending ? "Procesando…" : ""}
          </span>
        </form>
      </section>
      <footer className="sbx-b2b-footer">
        {["Términos y condiciones", "Política de privacidad", "Contáctanos"].map((label) => (
          <a ref={label === "Contáctanos" ? supportRef : undefined} className="sbx-b2b-focus" key={label} href="#" style={linkStyle}
            onClick={(event) => event.preventDefault()}>{label}</a>
        ))}
      </footer>
    </main>
  );
}
