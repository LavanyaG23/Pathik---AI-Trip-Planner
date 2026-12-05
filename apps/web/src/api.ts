import type { Itinerary, Problem } from "./types";

export type ApiStatus = "checking" | "online" | "offline";

export async function checkHealth(signal?: AbortSignal): Promise<boolean> {
  try {
    const res = await fetch("/healthz", { signal });
    if (!res.ok) return false;
    const body = (await res.json()) as { status?: string };
    return body.status === "ok";
  } catch {
    return false;
  }
}

export type ValidationResult =
  | { state: "valid"; requestId: string | null }
  | { state: "invalid"; detail: string; requestId: string | null }
  | { state: "unreachable" };

export async function validateItinerary(itinerary: Itinerary): Promise<ValidationResult> {
  try {
    const res = await fetch("/v1/itineraries/validate", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(itinerary),
    });
    const requestId = res.headers.get("x-request-id");
    if (res.ok) return { state: "valid", requestId };
    const contentType = res.headers.get("content-type") ?? "";
    if (contentType.includes("json")) {
      const problem = (await res.json()) as Partial<Problem>;
      return { state: "invalid", detail: problem.detail ?? problem.title ?? "Rejected", requestId };
    }
    return { state: "unreachable" };
  } catch {
    return { state: "unreachable" };
  }
}
