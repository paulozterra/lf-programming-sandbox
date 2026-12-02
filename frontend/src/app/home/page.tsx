"use client";

import { useEffect, useState } from "react";
import {
  HOME_ROUTE,
  LOGIN_ROUTE,
  SESSION_KEY,
  sessionIsValid,
} from "@/lib/sbx-b2b-login";

export default function HomePage() {
  const [authenticated, setAuthenticated] = useState(false);

  useEffect(() => {
    let active = true;
    const token = window.sessionStorage.getItem(SESSION_KEY) ?? "";
    void sessionIsValid(token).then((valid) => {
      if (!active) return;
      if (!valid) {
        window.sessionStorage.removeItem(SESSION_KEY);
        window.location.replace(`${LOGIN_ROUTE}?next=${HOME_ROUTE}`);
        return;
      }
      setAuthenticated(true);
    });
    return () => {
      active = false;
    };
  }, []);

  if (!authenticated) return null;
  return (
    <main>
      <h1>Welcome</h1>
    </main>
  );
}
