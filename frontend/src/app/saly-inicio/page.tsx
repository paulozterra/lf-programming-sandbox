"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import {
  SALY_HOME_ROUTE,
  SALY_LOGIN_ROUTE,
  SALY_SESSION_KEY,
  salyClearRejectedSession,
  salyErrorCatalog,
  salyTokens,
  salyValidateSession,
} from "@/lib/sbx-saly-login";

export default function SalyStartPage() {
  const [status, setStatus] = useState<"checking" | "valid" | "unavailable">("checking");

  useEffect(() => {
    let mounted = true;
    const token = window.sessionStorage.getItem(SALY_SESSION_KEY);
    if (!token) {
      window.location.replace(`${SALY_LOGIN_ROUTE}?next=${encodeURIComponent(SALY_HOME_ROUTE)}`);
      return;
    }
    void salyValidateSession(token).then((result) => {
      if (!mounted) return;
      if (result === "rejected") {
        salyClearRejectedSession();
        window.location.replace(SALY_LOGIN_ROUTE);
        return;
      }
      setStatus(result);
    });
    return () => {
      mounted = false;
    };
  }, []);

  return (
    <main
      style={{
        minHeight: "100dvh",
        boxSizing: "border-box",
        padding: salyTokens.spacing.space_32,
        fontFamily: salyTokens.typography.type_family,
        background: salyTokens.light.saly_page,
        color: salyTokens.light.saly_ink,
      }}
    >
      {status === "valid" ? (
        <section>
          <h1 style={salyTokens.typography.type_heading}>Vista de referencia</h1>
          <Link href={SALY_HOME_ROUTE} style={{ ...salyTokens.typography.type_body, color: salyTokens.light.saly_cta }}>
            Ir a Inicio
          </Link>
        </section>
      ) : status === "unavailable" ? (
        <section role="alert">
          <h1 style={salyTokens.typography.type_heading}>{salyErrorCatalog["SBX-SALY-LOGIN-E-NETWORK"].title}</h1>
          <p style={salyTokens.typography.type_body}>{salyErrorCatalog["SBX-SALY-LOGIN-E-NETWORK"].message}</p>
        </section>
      ) : (
        <p role="status" style={salyTokens.typography.type_body}>Validando sesión…</p>
      )}
    </main>
  );
}
