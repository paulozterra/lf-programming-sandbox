import Link from "next/link";
import { SALY_RECOVERY_ROUTE } from "@/lib/sbx-saly-login";

export default function SalyLoginPage() {
  return (
    <main>
      <input id="saly-email" name="email" type="email" autoComplete="username" />
      <Link href={SALY_RECOVERY_ROUTE}>¿Olvidaste tu contraseña?</Link>
    </main>
  );
}
