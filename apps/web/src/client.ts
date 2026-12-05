import type { components } from "./api-schema";

type Schemas = components["schemas"];
export type ApiUser = Schemas["UserOut"];
export type ApiChat = Schemas["ChatOut"];
export type ApiExpense = Schemas["ExpenseOut"];
export type ApiExpenseList = Schemas["ExpenseListOut"];
type ExpenseItemIn = Schemas["ExpenseItemIn"];

const TOKEN_KEY = "pathik.token";

/** The server answered, but with an error. */
export class ApiProblem extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
  ) {
    super(message);
  }
}

/** The server could not be reached at all. */
export class ApiUnreachable extends Error {
  constructor() {
    super("The Pathik server is unreachable.");
  }
}

let token: string | null = readToken();

function readToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

function storeToken(value: string | null): void {
  token = value;
  try {
    if (value) localStorage.setItem(TOKEN_KEY, value);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    // The session then lasts until the page closes.
  }
}

interface Options {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

async function request<T>(path: string, options: Options = {}): Promise<T> {
  const headers: Record<string, string> = { ...options.headers };
  if (options.body !== undefined) headers["content-type"] = "application/json";
  if (token) headers.authorization = `Bearer ${token}`;

  let res: Response;
  try {
    res = await fetch(path, {
      method: options.method ?? "GET",
      headers,
      body: options.body === undefined ? undefined : JSON.stringify(options.body),
      signal: options.signal,
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiUnreachable();
  }

  if (res.status === 204) return undefined as T;

  const isJson = (res.headers.get("content-type") ?? "").includes("json");
  // A gateway or dev proxy with no API behind it answers 5xx without a problem document.
  if (res.status >= 500 && !isJson) throw new ApiUnreachable();
  const payload: unknown = isJson ? await res.json().catch(() => null) : null;
  if (!res.ok) {
    const problem = (payload ?? {}) as { code?: string; detail?: string; title?: string };
    throw new ApiProblem(
      res.status,
      problem.code ?? "error",
      problem.detail ?? problem.title ?? `Request failed (${res.status})`,
    );
  }
  return payload as T;
}

/**
 * Starts the session. An existing guest token is refreshed so the same guest (and their chats)
 * carries on; without one, or if it is no longer valid, a new guest is created.
 */
export async function startSession(): Promise<ApiUser> {
  const auth = await request<Schemas["GuestAuthOut"]>("/v1/auth/guest", { method: "POST" });
  storeToken(auth.access_token);
  return auth.user;
}

export const renameMe = (name: string) =>
  request<ApiUser>("/v1/me", { method: "PATCH", body: { name } });

export async function deleteMe(): Promise<void> {
  await request<void>("/v1/me", { method: "DELETE" });
  storeToken(null);
}

export async function listChats(): Promise<ApiChat[]> {
  const out: ApiChat[] = [];
  let cursor: string | null = null;
  // The history sidebar is capped, so a few pages are plenty.
  for (let page = 0; page < 3; page += 1) {
    const query: string = `limit=100${cursor ? `&cursor=${encodeURIComponent(cursor)}` : ""}`;
    const data: Schemas["ChatListOut"] = await request(`/v1/chats?${query}`);
    out.push(...data.items);
    cursor = data.next_cursor;
    if (!cursor) break;
  }
  return out;
}

export const getChat = (id: string) => request<ApiChat>(`/v1/chats/${id}`);

export const createChat = (title: string) =>
  request<ApiChat>("/v1/chats", { method: "POST", body: { title } });

export const deleteChat = (id: string) => request<void>(`/v1/chats/${id}`, { method: "DELETE" });

export const listExpenses = (chatId: string) =>
  request<ApiExpenseList>(`/v1/chats/${chatId}/expenses`);

// randomUUID only exists in secure contexts (https or localhost).
const uuid = () =>
  typeof crypto.randomUUID === "function"
    ? crypto.randomUUID()
    : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}${Math.random().toString(36).slice(2)}`;

export const addExpenses = (chatId: string, items: ExpenseItemIn[]) =>
  request<ApiExpenseList>(`/v1/chats/${chatId}/expenses`, {
    method: "POST",
    body: { items },
    headers: { "idempotency-key": uuid() },
  });

export const deleteExpense = (chatId: string, expenseId: string) =>
  request<{ summary: Schemas["ExpenseSummaryOut"] }>(`/v1/chats/${chatId}/expenses/${expenseId}`, {
    method: "DELETE",
  });

export type ApiMessage = Schemas["MessageOut"];
export type ApiArtifact = Schemas["ArtifactOut"];

export const listMessages = (chatId: string) =>
  request<Schemas["MessageListOut"]>(`/v1/chats/${chatId}/messages?limit=100`);

export const getArtifact = (id: string) => request<ApiArtifact>(`/v1/artifacts/${id}`);

export const sendMessage = (chatId: string, text: string) =>
  request<Schemas["StartedRunOut"]>(`/v1/chats/${chatId}/messages`, {
    method: "POST",
    body: { text },
    headers: { "idempotency-key": uuid() },
  });

export const cancelRun = (chatId: string, runId: string) =>
  request<Schemas["RunOut"]>(`/v1/chats/${chatId}/runs/${runId}/cancel`, { method: "POST" });

export const resumeRun = (
  chatId: string,
  runId: string,
  body: { interrupt_id: string; type: "clarify"; answers: Record<string, unknown> },
) =>
  request<Schemas["RunOut"]>(`/v1/chats/${chatId}/runs/${runId}/resume`, {
    method: "POST",
    body,
  });

export type EditOperation =
  | { op: "remove_stop"; stop_id: string }
  | { op: "swap_hotel"; stop_id: string; hotel_id: string }
  | { op: "move_stop"; stop_id: string; to_day: number; position?: number }
  | { op: "set_days"; days: number };

export const patchArtifact = (artifactId: string, baseVersion: number, operations: EditOperation[]) =>
  request<{ artifact: ApiArtifact; changes: { op: string; applied: boolean }[]; warnings: string[] }>(
    `/v1/artifacts/${artifactId}`,
    { method: "PATCH", body: { base_version: baseVersion, operations } },
  );

export const patchExpense = (
  chatId: string,
  expenseId: string,
  body: { amount_inr?: number; note?: string; category?: string; day?: number | null },
) =>
  request<{ item: ApiExpense }>(`/v1/chats/${chatId}/expenses/${expenseId}`, {
    method: "PATCH",
    body,
  });

export const listCities = () => request<{ items: { id: string }[] }>("/v1/cities");
export const getGuide = (id: string) => request<Record<string, unknown>>(`/v1/cities/${id}/guide`);

export type GuideIssue = Schemas["GuideFeedbackIn"]["issue"];
export const reportGuideItem = (cityId: string, body: Schemas["GuideFeedbackIn"]) =>
  request<void>(`/v1/cities/${cityId}/guide/feedback`, { method: "POST", body });

export interface RunEvent {
  seq: number;
  type: string;
  data: Record<string, unknown>;
}

/**
 * Follows a run's Server-Sent Events. `fetch` is used instead of `EventSource` because the stream
 * needs an Authorization header. If the connection drops it reconnects from the last event seen,
 * so nothing is missed or repeated.
 */
export async function* streamRun(
  chatId: string,
  runId: string,
  signal?: AbortSignal,
  after = 0,
): AsyncGenerator<RunEvent> {
  let last = after;
  let failures = 0;
  for (;;) {
    let finished = false;
    try {
      const res = await fetch(`/v1/chats/${chatId}/runs/${runId}/events`, {
        headers: {
          accept: "text/event-stream",
          authorization: `Bearer ${token ?? ""}`,
          "last-event-id": String(last),
        },
        signal,
      });
      if (!res.ok || !res.body) {
        if (res.status >= 400 && res.status < 500) throw new ApiProblem(res.status, "stream", "The run is not available.");
        throw new ApiUnreachable();
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        let cut = buffer.indexOf("\n\n");
        while (cut >= 0) {
          const frame = buffer.slice(0, cut);
          buffer = buffer.slice(cut + 2);
          cut = buffer.indexOf("\n\n");
          const event = parseFrame(frame);
          if (!event || event.seq <= last) continue;
          last = event.seq;
          failures = 0;
          yield event;
          if (event.type === "run.completed") finished = true;
        }
      }
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return;
      if (error instanceof ApiProblem) throw error;
      failures += 1;
      if (failures > 4) throw new ApiUnreachable();
    }
    if (finished) return;
    await new Promise((resolve) => setTimeout(resolve, 500 * (failures + 1)));
  }
}

function parseFrame(frame: string): RunEvent | null {
  let seq = 0;
  let type = "";
  const data: string[] = [];
  for (const line of frame.split("\n")) {
    if (line.startsWith("id:")) seq = Number(line.slice(3).trim());
    else if (line.startsWith("event:")) type = line.slice(6).trim();
    else if (line.startsWith("data:")) data.push(line.slice(5).trimStart());
  }
  if (!type || data.length === 0) return null; // comments such as keep-alives
  try {
    return { seq, type, data: JSON.parse(data.join("\n")) as Record<string, unknown> };
  } catch {
    return null;
  }
}
