"use client";

import { useEffect, useState, type CSSProperties } from "react";
import { tokens } from "@/lib/sbx-b2b-login";
import {
  formatMonthlySalary,
  listCollaborators,
  type ListResult,
} from "@/lib/sbx-colab-list";

const LOGIN_PATH = "/sbx-b2b-login?next=/sbx-colab-list";
const TITLE = "Colaboradores de la empresa";
const cellStyle: CSSProperties = {
  padding: tokens.space_16,
  borderBottom: `1px solid ${tokens.border_soft}`,
  textAlign: "left",
};

export default function SbxColabListPage() {
  const [result, setResult] = useState<ListResult | null>(null);

  useEffect(() => {
    const controller = new AbortController();
    void listCollaborators(controller.signal).then((next) => {
      if (controller.signal.aborted) return;
      if (next.status === 401) {
        window.location.assign(LOGIN_PATH);
        return;
      }
      setResult(next);
    });
    return () => controller.abort();
  }, []);

  if (!result || result.status === 401) {
    return <main aria-busy="true" />;
  }
  if (result.status === "error") {
    return (
      <main>
        <p role="alert">SBX-E-GENERIC</p>
      </main>
    );
  }

  return (
    <main
      style={{
        padding: tokens.space_24,
        color: tokens.navy_core,
        fontFamily: tokens.font_family_base,
      }}
    >
      <header
        style={{
          display: "flex",
          flexWrap: "wrap",
          alignItems: "center",
          justifyContent: "space-between",
          gap: tokens.space_16,
          marginBottom: tokens.space_24,
        }}
      >
        <h1 style={tokens.text_section_h2}>{TITLE}</h1>
        <button
          type="button"
          style={{
            padding: tokens.space_16,
            border: 0,
            borderRadius: tokens.radius_12,
            background: tokens.navy_core,
            color: tokens.card_surface,
            ...tokens.text_button,
          }}
        >
          Carga masiva
        </button>
      </header>
      {result.items.length === 0 ? (
        <p>No hay colaboradores registrados para tu empresa.</p>
      ) : (
        <div style={{ overflowX: "auto" }}>
          <table
            aria-label={TITLE}
            style={{ width: "100%", borderCollapse: "collapse" }}
          >
            <thead>
              <tr>
                <th scope="col" style={cellStyle}>
                  Nombres
                </th>
                <th scope="col" style={cellStyle}>
                  Documento
                </th>
                <th scope="col" style={cellStyle}>
                  Estado
                </th>
                <th scope="col" style={cellStyle}>
                  Sueldo mensual
                </th>
              </tr>
            </thead>
            <tbody>
              {result.items.map((collaborator) => (
                <tr key={collaborator.id}>
                  <td style={cellStyle}>{collaborator.full_name}</td>
                  <td style={cellStyle}>{collaborator.document_number}</td>
                  <td style={cellStyle}>{collaborator.status}</td>
                  <td style={cellStyle}>
                    {formatMonthlySalary(collaborator.monthly_salary)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </main>
  );
}
