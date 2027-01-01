import { createElement, useEffect, useState, type ReactElement } from "react";
import createClient from "openapi-fetch";
import type { operations, paths } from "@/lib/api/generated/sbx-saly-home";
import type { paths as loginPaths } from "@/lib/api/generated/sbx-saly-login";
import {
  SALY_HOME_ROUTE,
  SALY_LOGIN_ROUTE,
  SALY_SESSION_KEY,
  salyClearRejectedSession,
  salyTokens,
  type SalySessionStatus,
} from "@/lib/sbx-saly-login";

export const SALY_CONTEXT_KEY = "sbx-saly-context";
export const SALY_SIDEBAR_KEY = "sbx-saly-sidebar";
export const SALY_ALL_COMPANIES = "all";

// SBX-SALY-HOME-P-TIMEOUT: the only waiting time of the Home client (seconds), no retries.
export const SALY_HOME_TIMEOUT_SECONDS = 15;
const MILLISECONDS_PER_SECOND = 1000;
const HTTP_UNAUTHORIZED = 401;
const HTTP_FORBIDDEN = 403;
const HTTP_BAD_GATEWAY = 502;
const HTTP_UNAVAILABLE = 503;
const HTTP_GATEWAY_TIMEOUT = 504;

const api = createClient<paths>({
  baseUrl: process.env.NEXT_PUBLIC_API_BASE_URL ?? "",
});
const loginApi = createClient<loginPaths>({
  baseUrl: process.env.NEXT_PUBLIC_API_BASE_URL ?? "",
});

export type SalyHomeContext =
  operations["salyContext"]["responses"][200]["content"]["application/json"];
export type SalyHomeData =
  operations["salyHome"]["responses"][200]["content"]["application/json"];
export type SalyPermission = SalyHomeContext["permissions"][number];
export type SalyHomeErrorCode =
  | "SBX-SALY-HOME-E-LOAD"
  | "SBX-SALY-HOME-E-SESSION-EXPIRED"
  | "SBX-SALY-HOME-E-FORBIDDEN"
  | "SBX-SALY-HOME-E-UNEXPECTED";
export type SalyHomeResult<T> =
  | { ok: true; data: T }
  | { ok: false; code: SalyHomeErrorCode; traceCode?: string };

// Messages of the screen's error catalog (ERROR-SAFE-MESSAGE: title, message, action and reference code only).
export const salyHomeErrors: Record<
  SalyHomeErrorCode,
  { title: string; message: string; actionLabel: string }
> = {
  "SBX-SALY-HOME-E-LOAD": {
    title: "No pudimos consultar la información",
    message: "No es posible confirmar los datos de esta sección.",
    actionLabel: "Reintentar",
  },
  "SBX-SALY-HOME-E-SESSION-EXPIRED": {
    title: "Tu sesión terminó",
    message: "Por seguridad, vuelve a iniciar sesión.",
    actionLabel: "Iniciar sesión",
  },
  "SBX-SALY-HOME-E-FORBIDDEN": {
    title: "Acceso no disponible",
    message: "Tu permiso no habilita este recurso.",
    actionLabel: "Volver a Inicio",
  },
  "SBX-SALY-HOME-E-UNEXPECTED": {
    title: "No pudimos completar la operación",
    message: "Inténtalo de nuevo o comunícate con soporte.",
    actionLabel: "Reintentar",
  },
};

export const salyHomeTexts = {
  loading: "Consultando…",
  title: "Inicio",
  scopeSuffix: "Consulta lo que requiere atención y continúa con tu operación.",
  scopeMobile: "Tu operación, en un solo lugar.",
  allCompanies: "Todas las empresas",
  allScope: "Todas las empresas autorizadas",
  attentionTitle: "Requieren atención",
  attentionHint: "Solicitudes que requieren revisión.",
  attentionLink: "Ver autorizaciones",
  attentionEmpty: "No hay pendientes por atender en este alcance.",
  followUpOnly: "Solo seguimiento, sin acción de revisión.",
  quickTitle: "Accesos rápidos",
  quickHint: "Tus funciones habilitadas.",
  quickMore: "Ver todos los accesos",
  quickLess: "Ver menos",
  quickEmpty: "No tienes accesos habilitados.",
  recentTitle: "Operaciones recientes",
  recentHint: "Consulta el resultado de tus últimas cargas.",
  recentLink: "Ver historial",
  recentEmpty: "Aún no hay operaciones recientes en este alcance.",
  forbidden: "Tu perfil no tiene permiso para ver Inicio.",
  contextButton: "Cambiar corporación o empresa",
  contextTitle: "Seleccionar contexto",
  contextNote: "Solo empresas autorizadas de la corporación.",
  contextApply: "Aplicar selección",
  profileTitle: "Mi perfil",
  profileHint: "Preferencias y seguridad de tu cuenta.",
  profileTheme: "Tema visual",
  profileChangeCredential: "Cambiar contraseña",
  profileLogout: "Cerrar sesión",
  profileLogoutAll: "Cerrar todas las sesiones",
  referenceAction:
    "Esta acción es una vista de referencia: no se envía ninguna solicitud.",
  profileNote:
    "Acciones de seguridad de referencia. Requieren el servicio de autenticación SALY.",
  supportTitle: "Contáctenos",
  supportMessage:
    "El canal oficial de soporte aún no está definido. No se envía ningún dato.",
  supportWhatsapp: "Soporte por WhatsApp",
  close: "Cerrar",
  menuOpen: "Abrir menú",
  menuCollapse: "Contraer menú",
  menuExpand: "Expandir menú",
  workspace: "Espacio de trabajo",
  navigation: "Navegación · SALY Empresas",
  referenceTitle: "Vista de referencia",
  referenceMessage:
    "Este módulo se construirá en su propio pedido. No ejecuta operaciones.",
  referenceHome: "Ir a Inicio",
  referenceLogin: "Volver al inicio de sesión",
  pendingSuffix: "pendientes",
  checking: "Validando sesión…",
} as const;

export type SalyNavKey =
  "home" | "people" | "advances" | "approvals" | "payments" | "reports";
export type SalyQuickKey =
  "people" | "upload" | "offboard" | "approvals" | "payments" | "reports";
export type SalyIconName =
  | "home"
  | "people"
  | "advances"
  | "approvals"
  | "payments"
  | "reports"
  | "upload"
  | "offboard"
  | "clock"
  | "clipboard"
  | "building"
  | "chevron-right"
  | "chevron-down"
  | "chevron-up"
  | "whatsapp"
  | "collapse"
  | "menu";

export const salyNavItems: ReadonlyArray<{
  key: SalyNavKey;
  label: string;
  route: string;
  element: string;
  icon: SalyIconName;
}> = [
  {
    key: "home",
    label: "Inicio",
    route: SALY_HOME_ROUTE,
    element: "NAV-HOME",
    icon: "home",
  },
  {
    key: "people",
    label: "Colaboradores",
    route: "/saly-colaboradores",
    element: "NAV-PEOPLE",
    icon: "people",
  },
  {
    key: "advances",
    label: "Gestión de adelantos",
    route: "/saly-adelantos",
    element: "NAV-ADVANCES",
    icon: "advances",
  },
  {
    key: "approvals",
    label: "Autorizaciones",
    route: "/saly-autorizaciones",
    element: "NAV-APPROVALS",
    icon: "approvals",
  },
  {
    key: "payments",
    label: "Pagos y conciliación",
    route: "/saly-pagos",
    element: "NAV-PAYMENTS",
    icon: "payments",
  },
  {
    key: "reports",
    label: "Reportes",
    route: "/saly-reportes",
    element: "NAV-REPORTS",
    icon: "reports",
  },
];

export const salyQuickItems: ReadonlyArray<{
  key: SalyQuickKey;
  label: string;
  description: string;
  route: string;
  element: string;
  icon: SalyIconName;
}> = [
  {
    key: "people",
    label: "Colaboradores",
    description: "Gestionar personal",
    route: "/saly-colaboradores",
    element: "QUICK-PEOPLE",
    icon: "people",
  },
  {
    key: "upload",
    label: "Nueva carga",
    description: "Cargar colaboradores",
    route: "/saly-colaboradores/carga",
    element: "QUICK-UPLOAD",
    icon: "upload",
  },
  {
    key: "offboard",
    label: "Bajas",
    description: "Gestionar bajas",
    route: "/saly-colaboradores/bajas",
    element: "QUICK-OFFBOARD",
    icon: "offboard",
  },
  {
    key: "approvals",
    label: "Autorizaciones",
    description: "Revisar solicitudes",
    route: "/saly-autorizaciones",
    element: "QUICK-APPROVALS",
    icon: "approvals",
  },
  {
    key: "payments",
    label: "Pagos",
    description: "Consultar y registrar",
    route: "/saly-pagos",
    element: "QUICK-PAYMENTS",
    icon: "payments",
  },
  {
    key: "reports",
    label: "Reportes",
    description: "Consultar reportes",
    route: "/saly-reportes",
    element: "QUICK-REPORTS",
    icon: "reports",
  },
];

export const SALY_QUICK_MOBILE_VISIBLE = 4;
export const SALY_DRAWER_MAX_WIDTH = 900;

export const salyTaskDescriptions: Record<string, string> = {
  LOAD_REQUESTS: "Revisar solicitudes de colaboradores",
  HR_EXCEPTIONS: "Revisar casos de onboarding",
};

// Values of the registered Saly Home visual specification, on top of the design-system tokens.
export const salyHomeTokens = {
  light: {
    surface: salyTokens.light.saly_page,
    canvas: salyTokens.light.saly_canvas,
    ink: salyTokens.light.saly_ink,
    muted: salyTokens.light.saly_muted,
    border: salyTokens.light.saly_border,
    link: salyTokens.light.saly_cta,
    tint: salyTokens.light.saly_mint,
    amberBg: "#FFF4DF",
    amber: "#9B5D0A",
    avatarBg: "#EAF9EE",
    shadow: "rgba(8, 22, 49, 0.024) 0px 2px 12px 0px",
    topbar: salyTokens.light.saly_page,
    contextLabel: "#5C6577",
  },
  dark: {
    surface: "#172235",
    canvas: salyTokens.dark.saly_page,
    ink: "#EDF3FB",
    muted: "#B4C0D0",
    border: "#33445C",
    link: "#76E39A",
    tint: "#183B30",
    amberBg: "#3B2D20",
    amber: "#F4C477",
    avatarBg: "#183B30",
    shadow: "rgba(8, 22, 49, 0.024) 0px 2px 12px 0px",
    topbar: "#172235",
    contextLabel: "#B4C0D0",
  },
  sidebar: {
    bg: salyTokens.light.saly_brand_navy,
    text: "#C9D5E6",
    hover: "rgba(255, 255, 255, 0.07)",
    divider: "rgba(255, 255, 255, 0.14)",
    headerContext: "#C8D9DB",
    activeBg: salyTokens.light.saly_cta,
    activeText: salyTokens.light.saly_cta_text,
  },
  dialogShadow: "rgba(0, 0, 0, 0.333) 0px 20px 70px 0px",
  scrim: "rgba(8, 14, 30, 0.5)",
  measures: {
    sidebar_width: 220,
    sidebar_collapsed_width: 76,
    drawer_width: 235,
    topbar_height: 60,
    tablet_topbar_row: 59,
    mobile_topbar_row: 62,
    context_button_height: 48,
    content_padding_desktop: 22,
    content_padding_compact: 16,
    dialog_width: 460,
    dialog_padding: 22,
    dialog_padding_mobile: 18,
    dialog_margin_mobile: 17,
    dialog_radius: 16,
    card_gap: 12,
    quick_gap: 10,
    quick_gap_mobile: 8,
    link_width_attention_mobile: 152,
    link_width_recent_mobile: 106,
    topbar_height_tablet: 114,
    topbar_height_mobile: 120,
    touch_target_mobile: 44,
    support_bar_height: 50,
    support_button_width: 209,
    attention_card_height: 64,
    attention_panel_card_height: 52,
    attention_toggle_height: 46,
    panel_toggle_height: 54,
    quick_height: 56,
    quick_height_tablet: 58,
    quick_height_mobile: 70,
    table_row_height: 41,
    logo_wide_width: 120,
    logo_wide_height: 45,
    logo_square_width: 44,
    logo_square_height: 44,
    logo_mobile_width: 100,
    logo_mobile_height: 42,
    logo_tablet_size: 36,
    session_notice_milliseconds: 3000,
  },
} as const;

// SBX-SALY-HOME-R-DESIGN-TOKENS: the scale of the registered visual specification (type, space, radius, sizes).
export const salyHomeScale = {
  fontSize: {
    p11: "11px",
    p12: "12px",
    p14: "14px",
    p20: "20px",
    p22: "22px",
  },
  line: {
    p14: "14px",
    p16: "16px",
    p20: "20px",
    p28: "28px",
    p30: "30px",
  },
  space: {
    p0: "0",
    p2: "2px",
    p4: "4px",
    p5: "5px",
    p6: "6px",
    p8: "8px",
    p10: "10px",
    p12: "12px",
    p14: "14px",
    p16: "16px",
    p17: "17px",
  },
  radius: {
    p4: "4px",
    p8: "8px",
    p9: "9px",
    p10: "10px",
    p12: "12px",
    p20: "20px",
  },
  size: {
    p6: "6px",
    p20: "20px",
    p24: "24px",
    p25: "25px",
    p28: "28px",
    p30: "30px",
    p32: "32px",
    p33: "33px",
    p37: "37px",
    p38: "38px",
    p40: "40px",
    p44: "44px",
    p99: "99px",
    p105: "105px",
  },
  weight: {
    w400: 400,
    w600: 600,
    w700: 700,
  },
} as const;

export type SalyViewport = "mobile" | "tablet" | "desktop";

export function salyViewportOf(width: number): SalyViewport {
  if (width <= salyTokens.viewport.mobileMax) return "mobile";
  if (width <= salyTokens.viewport.tabletMax) return "tablet";
  return "desktop";
}

export function useSalyViewport(): {
  viewport: SalyViewport;
  drawer: boolean;
  ready: boolean;
} {
  const [width, setWidth] = useState<number | null>(null);
  useEffect(() => {
    const update = () => setWidth(window.innerWidth);
    window.addEventListener("resize", update);
    queueMicrotask(update);
    return () => window.removeEventListener("resize", update);
  }, []);
  if (width === null)
    return { viewport: "desktop", drawer: false, ready: false };
  return {
    viewport: salyViewportOf(width),
    drawer: width <= SALY_DRAWER_MAX_WIDTH,
    ready: true,
  };
}

export function salyInitials(name: string): string {
  const words = name.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return "";
  const letters =
    words.length > 1 ? `${words[0][0]}${words[1][0]}` : words[0].slice(0, 2);
  return letters.toUpperCase();
}

export function salyProfileLabel(profile: string): string {
  const last = profile.split("-").pop() ?? profile;
  return last.charAt(0).toUpperCase() + last.slice(1).toLowerCase();
}

export function salyFormatDate(isoDate: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(isoDate);
  return match ? `${match[3]}/${match[2]}/${match[1]}` : isoDate;
}

export function salyNavFor(permissions: readonly SalyPermission[]) {
  return salyNavItems.filter((item) => permissions.includes(item.key));
}

export function salyQuickFor(permissions: readonly SalyPermission[]) {
  return salyQuickItems.filter((item) => permissions.includes(item.key));
}

export function salyCompaniesOf(context: SalyHomeContext, corporation: string) {
  return context.companies.filter(
    (company) => company.corporation_code === corporation,
  );
}

export function salyScopeLabel(
  context: SalyHomeContext,
  corporation: string,
  company: string,
): string {
  if (company === SALY_ALL_COMPANIES) return salyHomeTexts.allScope;
  return (
    context.companies.find((item) => item.code === company)?.name ??
    salyHomeTexts.allScope
  );
}

export function salyValidScope(
  context: SalyHomeContext,
  corporation: string | null,
  company: string | null,
): { corporation: string; company: string } {
  const knownCorporation = context.corporations.find(
    (item) => item.code === corporation,
  );
  const fallback = context.corporations[0]?.code ?? "";
  const chosen = knownCorporation ? knownCorporation.code : fallback;
  const knownCompany =
    company === SALY_ALL_COMPANIES ||
    salyCompaniesOf(context, chosen).some((item) => item.code === company);
  return {
    corporation: chosen,
    company: knownCompany && company ? company : SALY_ALL_COMPANIES,
  };
}

export function salyStoredScope(): {
  corporation: string | null;
  company: string | null;
} {
  if (typeof window === "undefined")
    return { corporation: null, company: null };
  try {
    const raw = window.sessionStorage.getItem(SALY_CONTEXT_KEY);
    const parsed = raw
      ? (JSON.parse(raw) as { corporation?: unknown; company?: unknown })
      : {};
    return {
      corporation:
        typeof parsed.corporation === "string" ? parsed.corporation : null,
      company: typeof parsed.company === "string" ? parsed.company : null,
    };
  } catch {
    return { corporation: null, company: null };
  }
}

export function salyStoreScope(corporation: string, company: string): void {
  try {
    window.sessionStorage.setItem(
      SALY_CONTEXT_KEY,
      JSON.stringify({ corporation, company }),
    );
  } catch {
    // Without storage the selection still applies to the current visit.
  }
}

export function salyStoredSidebarCollapsed(): boolean {
  if (typeof window === "undefined") return false;
  try {
    return window.localStorage.getItem(SALY_SIDEBAR_KEY) === "collapsed";
  } catch {
    return false;
  }
}

export function salyStoreSidebarCollapsed(collapsed: boolean): void {
  try {
    window.localStorage.setItem(
      SALY_SIDEBAR_KEY,
      collapsed ? "collapsed" : "expanded",
    );
  } catch {
    // The preference is lost, the menu keeps working.
  }
}

export function salyStoredToken(): string | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage.getItem(SALY_SESSION_KEY);
  } catch {
    return null;
  }
}

function safeTraceCode(traceCode: unknown): string | undefined {
  return typeof traceCode === "string" && /^[A-Za-z0-9-]{4,64}$/.test(traceCode)
    ? traceCode
    : undefined;
}

function failure(
  status: number,
  body: { trace_code?: unknown } | undefined,
  fallback: SalyHomeErrorCode,
): { ok: false; code: SalyHomeErrorCode; traceCode?: string } {
  const traceCode = safeTraceCode(body?.trace_code);
  if (status === HTTP_UNAUTHORIZED) {
    return { ok: false, code: "SBX-SALY-HOME-E-SESSION-EXPIRED", traceCode };
  }
  if (status === HTTP_FORBIDDEN)
    return { ok: false, code: "SBX-SALY-HOME-E-FORBIDDEN", traceCode };
  // A bad gateway or a gateway timeout is the network error of the screen: no reference code, whatever the body says.
  if (status === HTTP_BAD_GATEWAY || status === HTTP_GATEWAY_TIMEOUT)
    return { ok: false, code: "SBX-SALY-HOME-E-LOAD" };
  // The service itself reports it is unavailable: a load problem that keeps the server's reference code.
  if (status === HTTP_UNAVAILABLE)
    return { ok: false, code: "SBX-SALY-HOME-E-LOAD", traceCode };
  return { ok: false, code: fallback, traceCode };
}

function timeoutSignal(): AbortSignal {
  return AbortSignal.timeout(
    SALY_HOME_TIMEOUT_SECONDS * MILLISECONDS_PER_SECOND,
  );
}

export type SalySessionCheck = {
  status: SalySessionStatus;
  traceCode?: string;
};

// Same operation as the login's session check, but it keeps the server's reference code of a 401 or 503.
async function salyRequestSession(token: string): Promise<SalySessionCheck> {
  if (!token) return { status: "rejected" };
  try {
    const { response, data, error } = await loginApi.GET(
      "/api/saly/auth/session",
      {
        headers: { Authorization: `Bearer ${token}` },
        cache: "no-store",
      },
    );
    if (response.status === 200 && data?.portal === "SALY_EMPRESAS")
      return { status: "valid" };
    const traceCode = safeTraceCode(
      (error as { trace_code?: unknown } | undefined)?.trace_code,
    );
    if (response.status === HTTP_UNAUTHORIZED)
      return { status: "rejected", traceCode };
    if (response.status === HTTP_UNAVAILABLE)
      return { status: "unavailable", traceCode };
    return { status: "unavailable" };
  } catch {
    return { status: "unavailable" };
  }
}

// The session check of the login has no waiting limit of its own: here it shares the Home timeout, no retries.
export async function salyCheckSession(
  token: string,
): Promise<SalySessionCheck> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const limit = new Promise<SalySessionCheck>((resolve) => {
    timer = setTimeout(
      () => resolve({ status: "unavailable" }),
      SALY_HOME_TIMEOUT_SECONDS * MILLISECONDS_PER_SECOND,
    );
  });
  try {
    return await Promise.race([salyRequestSession(token), limit]);
  } finally {
    clearTimeout(timer);
  }
}

export async function salyFetchContext(
  token: string,
): Promise<SalyHomeResult<SalyHomeContext>> {
  try {
    const { response, data, error } = await api.GET("/api/saly/context", {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: timeoutSignal(),
    });
    if (response.status === 200 && data) return { ok: true, data };
    return failure(
      response.status,
      error as { trace_code?: unknown } | undefined,
      "SBX-SALY-HOME-E-UNEXPECTED",
    );
  } catch {
    return { ok: false, code: "SBX-SALY-HOME-E-LOAD" };
  }
}

export async function salyFetchHome(
  token: string,
  corporation: string,
  company: string,
): Promise<SalyHomeResult<SalyHomeData>> {
  try {
    const { response, data, error } = await api.GET("/api/saly/home", {
      params: { query: { corporation, company } },
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal: timeoutSignal(),
    });
    if (response.status === 200 && data) return { ok: true, data };
    return failure(
      response.status,
      error as { trace_code?: unknown } | undefined,
      "SBX-SALY-HOME-E-UNEXPECTED",
    );
  } catch {
    return { ok: false, code: "SBX-SALY-HOME-E-LOAD" };
  }
}

// Reuses the login's logout operation; the token is dropped whatever the server answers.
export async function salyLogout(token: string): Promise<void> {
  try {
    await loginApi.POST("/api/saly/auth/logout", {
      headers: { Authorization: `Bearer ${token}` },
      signal: timeoutSignal(),
    });
  } catch {
    // The session is closed locally even if the server could not be reached.
  }
  salyClearRejectedSession();
}

const REFERENCE_TITLE_ID = "sbx-saly-reference-title";

type PlaceholderStatus = "checking" | "with-session" | "without-session";

// "Vista de referencia": destination of the menu entries whose module does not exist yet.
export function SalyReferenceView(): ReactElement {
  const [status, setStatus] = useState<PlaceholderStatus>("checking");
  useEffect(() => {
    // Navigating here moves the focus to the page title.
    if (status !== "checking")
      document
        .getElementById(REFERENCE_TITLE_ID)
        ?.focus({ preventScroll: true });
  }, [status]);
  useEffect(() => {
    let mounted = true;
    const token = salyStoredToken();
    if (!token) {
      queueMicrotask(() => {
        if (mounted) setStatus("without-session");
      });
    } else {
      void salyCheckSession(token).then((result) => {
        if (!mounted) return;
        if (result.status === "rejected") salyClearRejectedSession();
        setStatus(
          result.status === "rejected" ? "without-session" : "with-session",
        );
      });
    }
    return () => {
      mounted = false;
    };
  }, []);

  const light = salyHomeTokens.light;
  const type = salyTokens.typography;
  const linkStyle = {
    ...type.type_body,
    color: light.link,
    display: "inline-flex",
    alignItems: "center",
    minHeight: salyTokens.spacing.control_size_min,
  };
  return createElement(
    "main",
    {
      style: {
        minHeight: "100dvh",
        boxSizing: "border-box",
        padding: salyTokens.spacing.space_32,
        fontFamily: type.type_family,
        background: light.canvas,
        color: light.ink,
      },
    },
    status === "checking"
      ? createElement(
          "p",
          { role: "status", style: type.type_body },
          salyHomeTexts.checking,
        )
      : createElement(
          "section",
          null,
          createElement(
            "h1",
            {
              id: REFERENCE_TITLE_ID,
              tabIndex: -1,
              style: { ...type.type_heading, outline: "none" },
            },
            salyHomeTexts.referenceTitle,
          ),
          createElement(
            "p",
            { style: type.type_body },
            salyHomeTexts.referenceMessage,
          ),
          createElement(
            "a",
            {
              href:
                status === "with-session" ? SALY_HOME_ROUTE : SALY_LOGIN_ROUTE,
              style: linkStyle,
            },
            status === "with-session"
              ? salyHomeTexts.referenceHome
              : salyHomeTexts.referenceLogin,
          ),
        ),
  );
}
