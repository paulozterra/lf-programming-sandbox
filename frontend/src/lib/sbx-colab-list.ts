import createClient from "openapi-fetch";
import type { components, paths } from "@/lib/api/generated/sbx-colab-list";
import { SESSION_KEY } from "@/lib/sbx-b2b-login";

export type Collaborator = components["schemas"]["Collaborator"];
export type ListResult =
  | { status: 200; items: Collaborator[] }
  | { status: 401 }
  | { status: "error" };

const api = createClient<paths>({ baseUrl: process.env.NEXT_PUBLIC_API_BASE_URL ?? "" });

export async function listCollaborators(signal?: AbortSignal): Promise<ListResult> {
  try {
    const token = window.sessionStorage.getItem(SESSION_KEY);
    if (!token) {
      return { status: 401 };
    }
    const { data, response } = await api.GET("/api/v1/collaborators", {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
      signal,
    });
    if (response.status === 401) {
      if (!signal?.aborted && window.sessionStorage.getItem(SESSION_KEY) === token) {
        window.sessionStorage.removeItem(SESSION_KEY);
      }
      return { status: 401 };
    }
    if (response.status !== 200 || !data || !Array.isArray(data.items)) {
      return { status: "error" };
    }
    return { status: 200, items: data.items };
  } catch {
    return { status: "error" };
  }
}

export function formatMonthlySalary(salary: Collaborator["monthly_salary"]): string {
  const [whole, fraction] = salary.amount.split(".");
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ",");
  return `S/ ${grouped}.${fraction}`;
}
