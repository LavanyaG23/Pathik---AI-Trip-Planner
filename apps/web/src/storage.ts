import type { ApiChat } from "./client";
import type { ChatMessage } from "./components/MessageView";
import type { Expense } from "./expenses";
import type { RouteRequest, TripBrief } from "./types";

export const DEFAULT_TITLE = "New chat";
const MAX_TRANSCRIPTS = 40;
const transcriptKey = (userId: string) => `pathik.transcripts.v1.${userId}`;

/**
 * A chat in the UI. Its identity, title and expenses live on the server; the conversation itself
 * (messages, plan artifacts, follow-up context) is kept in this browser until the planning
 * endpoints store it server-side.
 */
export interface ChatRecord {
  id: string;
  title: string;
  createdAt: number;
  updatedAt: number;
  messages: ChatMessage[];
  brief: TripBrief | null;
  route: RouteRequest | null;
  expenses: Expense[];
  /** Whether the chat exists on the server. A draft becomes persisted on its first message. */
  persisted: boolean;
  /** Whether `expenses` reflects the server. Drafts have nothing to load. */
  expensesLoaded: boolean;
}

interface Transcript {
  messages: ChatMessage[];
  brief: TripBrief | null;
  route: RouteRequest | null;
}

export interface TranscriptStore {
  activeId: string;
  chats: Record<string, Transcript & { updatedAt: number }>;
}

/** Only drafts can be empty; a chat that exists on the server is always worth listing. */
export const isEmptyChat = (c: ChatRecord) =>
  !c.persisted && c.messages.length === 0 && c.expenses.length === 0;

export function newChatRecord(): ChatRecord {
  const now = Date.now();
  return {
    id: `draft_${now.toString(36)}${Math.random().toString(36).slice(2, 7)}`,
    title: DEFAULT_TITLE,
    createdAt: now,
    updatedAt: now,
    messages: [],
    brief: null,
    route: null,
    expenses: [],
    persisted: false,
    expensesLoaded: true,
  };
}

export const titleFrom = (text: string) => {
  const clean = text.replace(/\s+/g, " ").trim();
  return clean.length > 42 ? `${clean.slice(0, 41)}…` : clean || DEFAULT_TITLE;
};

// A reply interrupted by a refresh can never finish, so mark it complete.
const settle = (messages: ChatMessage[]): ChatMessage[] =>
  messages.map((m) =>
    m.done ? m : { ...m, done: true, text: m.text || "Planning was interrupted." },
  );

export function loadTranscripts(userId: string): TranscriptStore {
  try {
    const raw = localStorage.getItem(transcriptKey(userId));
    if (raw) {
      const data = JSON.parse(raw) as Partial<TranscriptStore>;
      return { activeId: data.activeId ?? "", chats: data.chats ?? {} };
    }
  } catch {
    // Fall through to an empty store.
  }
  return { activeId: "", chats: {} };
}

/** Writes the store, dropping the oldest conversations until it fits. Returns false on failure. */
export function writeTranscripts(userId: string, store: TranscriptStore): boolean {
  // Chats carry map geometry, so the quota can run out.
  let ids = Object.keys(store.chats)
    .sort((a, b) => store.chats[b].updatedAt - store.chats[a].updatedAt)
    .slice(0, MAX_TRANSCRIPTS);
  for (;;) {
    const chats = Object.fromEntries(ids.map((id) => [id, store.chats[id]]));
    try {
      localStorage.setItem(
        transcriptKey(userId),
        JSON.stringify({ activeId: store.activeId, chats }),
      );
      return true;
    } catch {
      if (ids.length <= 1) return false;
      ids = ids.slice(0, -1);
    }
  }
}

export function clearTranscripts(userId: string): void {
  try {
    localStorage.removeItem(transcriptKey(userId));
  } catch {
    // Ignore storage failures.
  }
}

export function saveTranscripts(userId: string, chats: ChatRecord[], activeId: string): void {
  const store: TranscriptStore = {
    activeId,
    chats: Object.fromEntries(
      chats
        .filter((c) => c.persisted && c.messages.length > 0)
        .map((c) => [
          c.id,
          { messages: c.messages, brief: c.brief, route: c.route, updatedAt: c.updatedAt },
        ]),
    ),
  };
  writeTranscripts(userId, store);
}

/** Joins a server chat with whatever conversation this browser kept for it. */
export function chatFromServer(chat: ApiChat, store: TranscriptStore): ChatRecord {
  const local = store.chats[chat.id];
  return {
    id: chat.id,
    title: chat.title,
    createdAt: Date.parse(chat.created_at),
    updatedAt: Math.max(Date.parse(chat.updated_at), local?.updatedAt ?? 0),
    messages: local ? settle(local.messages) : [],
    brief: local?.brief ?? null,
    route: local?.route ?? null,
    expenses: [],
    persisted: true,
    expensesLoaded: false,
  };
}

/** Chats written by earlier versions of the app, before there was a server. */
export interface LegacyChat {
  title: string;
  messages: ChatMessage[];
  brief: TripBrief | null;
  route: RouteRequest | null;
  expenses: Expense[];
}

const LEGACY_PREFIX = "pathik.chats.v2.";
const LEGACY_SINGLE = "pathik.chat.v1";

export function readLegacyChats(): { keys: string[]; chats: LegacyChat[] } {
  const keys: string[] = [];
  const chats: LegacyChat[] = [];
  try {
    for (let i = 0; i < localStorage.length; i += 1) {
      const key = localStorage.key(i);
      if (key?.startsWith(LEGACY_PREFIX) || key === LEGACY_SINGLE) keys.push(key);
    }
    for (const key of keys) {
      const data = JSON.parse(localStorage.getItem(key) ?? "null") as Partial<LegacyChat> & {
        chats?: Partial<LegacyChat>[];
      };
      const list = data?.chats ?? (data?.messages ? [data] : []);
      for (const c of list) {
        const messages = Array.isArray(c.messages) ? c.messages : [];
        const expenses = Array.isArray(c.expenses) ? c.expenses : [];
        if (messages.length === 0 && expenses.length === 0) continue;
        const first = messages.find((m) => m.role === "user");
        chats.push({
          title: c.title || (first ? titleFrom(first.text) : DEFAULT_TITLE),
          messages: settle(messages),
          brief: c.brief ?? null,
          route: c.route ?? null,
          expenses,
        });
      }
    }
  } catch {
    // Unreadable legacy data is left alone.
  }
  return { keys, chats };
}

export function clearLegacyChats(keys: string[]): void {
  try {
    for (const key of keys) localStorage.removeItem(key);
  } catch {
    // Ignore storage failures.
  }
}
