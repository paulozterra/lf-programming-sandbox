import createClient from "openapi-fetch";
import type { components, paths } from "@/lib/api/generated/sbx-b2b-login";

export const LOGIN_ROUTE = "/sbx-b2b-login";
export const REMINDERS_ROUTE = "/sbx-rem-list";
export const HOME_ROUTE = "/home";
export const SESSION_KEY = "sbx-session-token";
const api = createClient<paths>({ baseUrl: process.env.NEXT_PUBLIC_API_BASE_URL ?? "" });

export const tokens = {
  navy_core: "#0F172A",
  navy_muted: "#334155",
  warm_surface: "#FDFCFA",
  card_surface: "#FFFFFF",
  border_soft: "#E2E8F0",
  error_bg: "#FEE2E2",
  error_text: "#991B1B",
  green_action: "#109044",
  green_action_hover: "#0d7336",
  blue_brand_accent: "#2563EB",
  space_4: "4px",
  space_8: "8px",
  space_12: "12px",
  space_16: "16px",
  space_24: "24px",
  space_32: "32px",
  space_40: "40px",
  space_48: "48px",
  space_64: "64px",
  space_128: "128px",
  sbx_auth_form_max_width: "560px",
  sbx_auth_form_inset_end_desktop: "200px",
  sbx_auth_form_width_tablet_ratio: "60%",
  sbx_page_padding_x: { desktop: "40px", tablet: "40px", mobile: "24px" },
  sbx_control_height: { desktop: "64px", tablet: "60px", mobile: "56px" },
  sbx_brand_logo_height: { desktop: "72px", tablet: "64px", mobile: "52px" },
  sbx_footer_height: { desktop: "72px", tablet: "92px", mobile: "68px" },
  sbx_main_offset_top: { desktop: "64px", tablet: "128px", mobile: "48px" },
  sbx_viewport_desktop_min: "1280px",
  sbx_viewport_tablet_max: "1279px",
  sbx_viewport_mobile_max: "767px",
  sbx_watermark_width: "25vw",
  sbx_watermark_height: "60vh",
  sbx_watermark_opacity: 0.06,
  sbx_logo_asset: { src: "/brand/sbx-brand-logo-2l-light.png", width: 635, height: 255 },
  sbx_watermark_asset: { src: "/brand/sbx-brand-shield-watermark.png", width: 315, height: 357 },
  radius_12: "12px",
  radius_16: "16px",
  radius_24: "24px",
  text_section_h2: { fontSize: "32px", lineHeight: "40px", fontWeight: 700 },
  text_card_title: { fontSize: "18px", lineHeight: "26px", fontWeight: 700 },
  text_label: { fontSize: "14px", lineHeight: "20px", fontWeight: 600 },
  text_disclaimer: { fontSize: "12px", lineHeight: "18px", fontWeight: 400 },
  text_body: { fontSize: "16px", lineHeight: "24px" },
  text_body_small: { fontSize: "14px", lineHeight: "20px" },
  text_button: { fontSize: "14px", lineHeight: "20px", fontWeight: 700 },
  font_family_base: "Inter, sans-serif",
} as const;

export const errorCatalog = {
  "SBX-B2B-E-CREDENTIALS": {
    title: "No pudimos iniciar sesión",
    message: "No pudimos validar tus datos de acceso. Revisa la información e inténtalo nuevamente.",
    suggestedAction: "Verifica tu correo y contraseña. Si no recuerdas tu contraseña, utiliza la opción de recuperación.",
    actionLabel: "Revisar datos",
  },
  "SBX-B2B-E-RATE": {
    title: "Demasiadas solicitudes",
    message: "Se alcanzó temporalmente el límite de operaciones.",
    suggestedAction: "Espere unos minutos antes de volver a intentar.",
    actionLabel: "Reintentar después",
  },
  "SBX-B2B-E-NETWORK": {
    title: "Conexión interrumpida",
    message: "Se perdió la conexión durante la operación.",
    suggestedAction: "Verifique su conexión. La aplicación intentará recuperar el estado.",
    actionLabel: "Reintentar",
  },
  "SBX-B2B-E-UNEXPECTED": {
    title: "No pudimos completar la operación",
    message: "Ocurrió un error inesperado.",
    suggestedAction: "Use el código de referencia para solicitar soporte.",
    actionLabel: "Contactar soporte",
  },
} as const;
export type ErrorCode = keyof typeof errorCatalog;
type Failure = components["schemas"]["LoginFailure"];
type Success = components["schemas"]["LoginSuccess"];
export type Result = { ok: true; success: Success } | { ok: false; code: ErrorCode; correlationId?: string };

function known(code: unknown): code is ErrorCode {
  return typeof code === "string" && Object.prototype.hasOwnProperty.call(errorCatalog, code);
}
export async function authenticate(email: string, password: string): Promise<Result> {
  try {
    const { response, data, error } = await api.POST("/api/auth/login", { body: { email, password } });
    if (response.status === 200 && data?.outcome === "AUTHENTICATED" && data.token) {
      return { ok: true, success: data };
    }
    const failure = error as Failure | undefined;
    const fallback: ErrorCode = response.status === 401
      ? "SBX-B2B-E-CREDENTIALS"
      : response.status === 429
        ? "SBX-B2B-E-RATE"
        : response.status === 503
          ? "SBX-B2B-E-NETWORK"
          : "SBX-B2B-E-UNEXPECTED";
    return { ok: false, code: known(failure?.error_code) ? failure.error_code : fallback, correlationId: failure?.correlation_id };
  } catch {
    return { ok: false, code: "SBX-B2B-E-NETWORK" };
  }
}
export function returnPath(search: string): string {
  const next = new URLSearchParams(search).get("next");
  if (!next || !next.startsWith("/") || next.startsWith("//") || next.includes("\\")) {
    return HOME_ROUTE;
  }
  const hasControl = [...next].some((char) => {
    const code = char.charCodeAt(0);
    return code < 32 || code === 127;
  });
  return hasControl ? HOME_ROUTE : next;
}

export async function sessionIsValid(token: string): Promise<boolean> {
  if (!token) return false;
  try {
    const { response, data } = await api.GET("/api/auth/session", {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
    return response.status === 200 && typeof data?.username === "string";
  } catch {
    return false;
  }
}
