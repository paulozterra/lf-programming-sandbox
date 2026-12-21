import createClient from "openapi-fetch";
import type { operations, paths } from "@/lib/api/generated/sbx-saly-login";

export const SALY_LOGIN_ROUTE = "/saly-login";
export const SALY_HOME_ROUTE = "/saly-inicio";
export const SALY_RECOVERY_ROUTE = "/saly-recuperar";
export const SALY_SESSION_KEY = "sbx-saly-session-token";
export const SALY_THEME_KEY = "sbx-saly-theme";

// SBX-SALY-LOGIN-P-TIMEOUT: the only waiting time of the login client, declared once (seconds).
export const SALY_LOGIN_TIMEOUT_SECONDS = 15;
const MILLISECONDS_PER_SECOND = 1000;
// A proxy or gateway between the browser and the backend answers these; the backend never does.
const GATEWAY_STATUSES: readonly number[] = [502, 504];

const api = createClient<paths>({ baseUrl: process.env.NEXT_PUBLIC_API_BASE_URL ?? "" });

// SBX_SALY_DS_V1: values from the registered Saly design sheet.
export const salyTokens = {
  light: {
    saly_page: "#FFFFFF",
    saly_canvas: "#F5F7F7",
    saly_ink: "#081631",
    saly_muted: "#5C6577",
    saly_border: "#E4E8E8",
    saly_cta: "#008200",
    saly_cta_text: "#FFFFFF",
    saly_mint: "#EAF9EE",
    saly_error: "#991B1B",
    saly_error_bg: "#FEE2E2",
    saly_warning: "#92400E",
    saly_warning_bg: "#FEF3C7",
    saly_success_bg: "#DCFCE7",
    saly_brand_navy: "#090E3A",
  },
  dark: {
    saly_page: "#111B2B",
    saly_canvas: "#1D2B3E",
    saly_ink: "#F1F5F9",
    saly_muted: "#BAC7D8",
    saly_field: "#1B293D",
    saly_border: "#77869A",
    saly_link: "#71E5A0",
    saly_error: "#FFB4B4",
    saly_error_bg: "#46252D",
    saly_warning: "#FFD08A",
    saly_warning_bg: "#42321F",
    saly_success_bg: "#183B30",
  },
  spacing: {
    space_4: "4px",
    space_8: "8px",
    space_12: "12px",
    space_16: "16px",
    space_24: "24px",
    space_32: "32px",
    radius_8: "8px",
    radius_12: "12px",
    control_size_min: "44px",
  },
  typography: {
    type_family: "Inter, system-ui, sans-serif",
    type_caption: { fontSize: "12px", lineHeight: "16px", fontWeight: 400 },
    type_secondary: { fontSize: "14px", lineHeight: "20px", fontWeight: 400 },
    type_body: { fontSize: "16px", lineHeight: "24px", fontWeight: 400 },
    type_card: { fontSize: "20px", lineHeight: "28px", fontWeight: 700 },
    type_heading: { fontSize: "22px", lineHeight: "30px", fontWeight: 700 },
    type_label: { fontSize: "14px", lineHeight: "20px", fontWeight: 600 },
  },
  viewport: { mobileMax: 767, tabletMin: 768, tabletMax: 1023, desktopMin: 1024 },
  logo: {
    light: { src: "/brand/saly/sbx-saly-logo-light.png", width: 686, height: 430 },
    dark: { src: "/brand/saly/sbx-saly-logo-navy-wide.png", width: 1600, height: 600 },
  },
} as const;

// SBX_VISUAL_SPEC_V1 (SBX-SALY-LOGIN v2): measures and colors of the registered visual specification.
export const salyVisualTokens = {
  font_file: "/fonts/inter-4.1/InterVariable.woff2",
  layout_bg: "rgb(16, 31, 39)",
  veil_angle: "90deg",
  veil_from: "rgba(7, 18, 27, 0.8)",
  veil_to: "rgba(7, 18, 27, 0.333)",
  brand_text: "rgb(255, 255, 255)",
  brand_context: "rgb(241, 245, 249)",
  shadow_dark: "rgba(4, 10, 20, 0.4) 0px 18px 60px 0px",
  shadow_light: "rgba(8, 22, 49, 0.21) 0px 18px 60px 0px",
  radius_field: "10px",
  radius_cta: "14px",
  radius_select: "8px",
  radius_card: "22px",
  field_height: 48,
  select_height: 34,
  cta_height: 52,
  recovery_height: 26,
  legal_height: 28,
  icon_size: 20,
  card_gap: 18,
  mobile_gap: 20,
  logo_width: 160,
  logo_height: 60,
  mask_width: 68.6,
  mask_height: 43,
  mask_x: 45.7,
  mask_y: 8.5,
  desktop_brand_width: 792,
  desktop_brand_padding: 72,
  desktop_copy_width: 560,
  copy_size: 44.64,
  copy_line: 51.336,
  desktop_card_width: 488,
  desktop_card_padding: 32,
  desktop_card_border: 2,
  tablet_brand_width: 400,
  tablet_brand_padding: 26,
  tablet_copy_width_light: 356,
  tablet_copy_width_dark: 317,
  tablet_copy_size: 26,
  tablet_copy_line: 29.9,
  tablet_card_width: 406,
  tablet_card_padding: 20,
  mobile_padding: 20,
  mobile_logo_light_width: 72,
  mobile_logo_light_height: 45,
  mobile_logo_dark_width: 105,
  mobile_logo_dark_height: 39,
} as const;

export const salyErrorCatalog = {
  "SBX-SALY-LOGIN-E-CREDENTIALS": {
    title: "¿Problemas para ingresar?",
    message: "No pudimos validar tus datos. Revísalos e inténtalo otra vez.",
    suggestedAction: "Si olvidaste tu contraseña, usa la opción de recuperación.",
    actionLabel: "Entendido",
    recoveryLabel: "¿Olvidaste tu contraseña?",
  },
  "SBX-SALY-LOGIN-E-LOCKED": {
    title: "Acceso limitado por un momento",
    message: "Por seguridad, vuelve a intentarlo más tarde.",
    suggestedAction: null,
    actionLabel: "Entendido",
  },
  "SBX-SALY-LOGIN-E-NETWORK": {
    title: "Sin conexión",
    message: "Revisa tu conexión e inténtalo de nuevo.",
    suggestedAction: null,
    actionLabel: "Entendido",
  },
  "SBX-SALY-LOGIN-E-UNEXPECTED": {
    title: "No pudimos completar la operación",
    message: "Inténtalo de nuevo o comunícate con soporte.",
    suggestedAction: null,
    actionLabel: "Entendido",
  },
} as const;

export type SalyErrorCode = keyof typeof salyErrorCatalog;
export type SalyTheme = "system" | "light" | "dark";
type SalyLoginSuccess = operations["salyLogin"]["responses"][200]["content"]["application/json"];
export type SalyLoginResult =
  | { ok: true; data: SalyLoginSuccess }
  | { ok: false; code: SalyErrorCode; traceCode?: string };
export type SalySessionStatus = "valid" | "rejected" | "unavailable";

function knownErrorCode(code: unknown): code is SalyErrorCode {
  return typeof code === "string" && Object.prototype.hasOwnProperty.call(salyErrorCatalog, code);
}

function safeTraceCode(traceCode: unknown): string | undefined {
  return typeof traceCode === "string" && /^SBX-[0-9]{8}-[A-Z0-9]{8}$/.test(traceCode)
    ? traceCode
    : undefined;
}

export async function salyAuthenticate(email: string, password: string): Promise<SalyLoginResult> {
  try {
    const { response, data, error } = await api.POST("/api/saly/auth/login", {
      body: { email: email.trim().toLowerCase(), password },
      signal: AbortSignal.timeout(SALY_LOGIN_TIMEOUT_SECONDS * MILLISECONDS_PER_SECOND),
    });
    if (response.status === 200 && data?.outcome === "AUTHENTICATED" && data.session_token) {
      return { ok: true, data };
    }
    // The gateway body does not follow the contract: it is never used and there is no reference code.
    if (GATEWAY_STATUSES.includes(response.status)) return { ok: false, code: "SBX-SALY-LOGIN-E-NETWORK" };
    const serverError = error as { error_code?: unknown; trace_code?: unknown } | undefined;
    const fallback: SalyErrorCode =
      response.status === 401
        ? "SBX-SALY-LOGIN-E-CREDENTIALS"
        : response.status === 429
          ? "SBX-SALY-LOGIN-E-LOCKED"
          : response.status === 503
            ? "SBX-SALY-LOGIN-E-NETWORK"
            : "SBX-SALY-LOGIN-E-UNEXPECTED";
    return {
      ok: false,
      code: knownErrorCode(serverError?.error_code)
        ? serverError.error_code
        : serverError?.error_code === undefined
          ? fallback
          : "SBX-SALY-LOGIN-E-UNEXPECTED",
      traceCode: safeTraceCode(serverError?.trace_code),
    };
  } catch {
    return { ok: false, code: "SBX-SALY-LOGIN-E-NETWORK" };
  }
}

export function salyRequestedRoute(search: string): string {
  const next = new URLSearchParams(search).get("next");
  if (!next || !next.startsWith("/saly-") || next.includes("\\") || next.startsWith("//")) {
    return SALY_HOME_ROUTE;
  }
  if ([...next].some((character) => character.charCodeAt(0) < 32 || character.charCodeAt(0) === 127)) {
    return SALY_HOME_ROUTE;
  }
  if (next.includes("//") || /%2f|%5c|%00|%2e/i.test(next)) return SALY_HOME_ROUTE;
  if (next.split(/[?#]/, 1)[0].split("/").some((segment) => segment === "." || segment === "..")) {
    return SALY_HOME_ROUTE;
  }
  return next === SALY_LOGIN_ROUTE ? SALY_HOME_ROUTE : next;
}

export async function salyValidateSession(token: string): Promise<SalySessionStatus> {
  if (!token) return "rejected";
  try {
    const { response, data } = await api.GET("/api/saly/auth/session", {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    if (response.status === 200 && data?.portal === "SALY_EMPRESAS") return "valid";
    return response.status === 401 ? "rejected" : "unavailable";
  } catch {
    return "unavailable";
  }
}

export function salyClearRejectedSession(): void {
  if (typeof window !== "undefined") window.sessionStorage.removeItem(SALY_SESSION_KEY);
}

export function salyStoredTheme(): SalyTheme {
  if (typeof window === "undefined") return "system";
  try {
    const stored = window.localStorage.getItem(SALY_THEME_KEY);
    return stored === "light" || stored === "dark" || stored === "system" ? stored : "system";
  } catch {
    return "system";
  }
}
