import Link from "next/link";
import { SALY_LOGIN_ROUTE } from "@/lib/sbx-saly-login";

export default function SalyRecoveryPage() {
  return (
    <main>
      <p>Vista de referencia</p>
      <Link href={SALY_LOGIN_ROUTE}>Iniciar sesión</Link>
    </main>
  );
}
