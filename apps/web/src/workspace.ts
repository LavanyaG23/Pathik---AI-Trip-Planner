import {
  type ApiChat,
  type ApiExpense,
  ApiProblem,
  addExpenses,
  createChat,
  getChat,
  listChats,
  startSession,
} from "./client";
import type { ApiUser } from "./client";
import type { Expense, NewExpense } from "./expenses";
import {
  type ChatRecord,
  chatFromServer,
  clearLegacyChats,
  loadTranscripts,
  readLegacyChats,
  type TranscriptStore,
  writeTranscripts,
} from "./storage";

export const toExpense = (e: ApiExpense): Expense => ({
  id: e.id,
  amount: e.amount_inr,
  category: e.category,
  note: e.note,
  day: e.day ?? null,
  createdAt: e.created_at,
});

/** The server limits a note to 60 characters and an amount to ten million rupees. */
export const toExpenseInput = (e: NewExpense) => ({
  amount_inr: Math.min(e.amount, 10_000_000),
  category: e.category,
  note: e.note.trim().slice(0, 60) || "Expense",
  day: e.day,
});

export interface Workspace {
  user: ApiUser;
  chats: ChatRecord[];
  store: TranscriptStore;
}

/**
 * Chats from before the server existed are uploaded once, then forgotten locally, so nothing
 * the user wrote is lost. Whatever fails stays in storage and is retried on the next start.
 */
async function importLegacy(userId: string): Promise<void> {
  const { keys, chats } = readLegacyChats();
  if (chats.length === 0) {
    clearLegacyChats(keys);
    return;
  }
  const store = loadTranscripts(userId);
  let failed = false;
  const base = Date.now() - chats.length;
  // Oldest first, so the newest ends up on top of the history.
  for (const [index, legacy] of [...chats].reverse().entries()) {
    try {
      const chat = await createChat(legacy.title.slice(0, 80));
      for (let i = 0; i < legacy.expenses.length; i += 20) {
        await addExpenses(chat.id, legacy.expenses.slice(i, i + 20).map(toExpenseInput));
      }
      store.chats[chat.id] = {
        messages: legacy.messages,
        brief: legacy.brief,
        route: legacy.route,
        updatedAt: base + index,
      };
    } catch (error) {
      if (!(error instanceof ApiProblem)) throw error;
      failed = true;
    }
  }
  // Only forget the old copy once the new one is safely written.
  if (writeTranscripts(userId, store) && !failed) clearLegacyChats(keys);
}

let inflight: Promise<Workspace> | null = null;

/** Concurrent callers (React strict mode mounts twice) share one start, so no duplicate guests. */
export function loadWorkspace(): Promise<Workspace> {
  inflight ??= start().finally(() => {
    inflight = null;
  });
  return inflight;
}

async function start(): Promise<Workspace> {
  const user = await startSession();
  await importLegacy(user.id);
  const store = loadTranscripts(user.id);

  const listed = await listChats();
  const known = new Set(listed.map((c) => c.id));
  // The server hides chats without expenses until it stores messages, so check the ones this
  // browser still holds a conversation for.
  const unlisted = (
    await Promise.all(
      Object.keys(store.chats)
        .filter((id) => !known.has(id))
        .map((id) =>
          getChat(id).catch((error: unknown) => {
            if (error instanceof ApiProblem && error.status === 404) return null;
            throw error;
          }),
        ),
    )
  ).filter((c): c is ApiChat => c !== null);

  const chats = [...listed, ...unlisted].map((c) => chatFromServer(c, store));
  return { user, chats, store };
}
