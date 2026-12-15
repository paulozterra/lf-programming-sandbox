import Link from "next/link";
import { SALY_HOME_ROUTE } from "@/lib/sbx-saly-login";

export default function SalyHomePage() {
  return (
    <main>
      <p>Vista de referencia</p>
      <Link href={SALY_HOME_ROUTE}>Inicio</Link>
    </main>
  );
}
