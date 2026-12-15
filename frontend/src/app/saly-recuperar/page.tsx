import Link from "next/link";
import { SALY_HOME_ROUTE, salyTokens } from "@/lib/sbx-saly-login";

export default function SalyRecoveryReferencePage() {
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
      <h1 style={salyTokens.typography.type_heading}>Vista de referencia</h1>
      <Link
        href={SALY_HOME_ROUTE}
        style={{ ...salyTokens.typography.type_body, color: salyTokens.light.saly_cta }}
      >
        Ir a Inicio
      </Link>
    </main>
  );
}
