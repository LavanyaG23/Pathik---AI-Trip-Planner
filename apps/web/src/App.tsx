import { Menu } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ArtifactPanel, type PanelTab } from "./components/ArtifactPanel";
import { Composer } from "./components/Composer";
import { type Artifact, type ChatMessage, MessageView } from "./components/MessageView";
import { ProfileDialog } from "./components/ProfileDialog";
import { Sidebar } from "./components/Sidebar";
import { StatusPill } from "./components/StatusPill";
import {
  type ApiUser,
  ApiProblem,
  ApiUnreachable,
  type EditOperation,
  addExpenses,
  createChat,
  deleteChat as deleteChatOnServer,
  deleteExpense,
  deleteMe,
  getArtifact,
  getGuide,
  listCities,
  listExpenses,
  listMessages,
  patchArtifact,
  patchExpense,
  renameMe,
  resumeRun,
  sendMessage,
  streamRun,
} from "./client";
import { type LoadedArtifact, artifactIdOf, mergeMessages, toArtifact, toChatMessage } from "./apiPlan";
import type { ClarifyQuestion } from "./components/MessageView";
import {
  CATEGORY_META,
  type Expense,
  type ExpenseIntent,
  budgetLine,
  describeExpense,
  detectExpenseIntent,
  newExpenseId,
  summarize,
} from "./expenses";
import { applyApiGuide, findGuide } from "./guides";
import { localPlanner } from "./planner";
import {
  type ChatRecord,
  DEFAULT_TITLE,
  clearTranscripts,
  isEmptyChat,
  newChatRecord,
  saveTranscripts,
  titleFrom,
} from "./storage";
import type { RouteRequest, TripBrief } from "./types";
import { loadWorkspace, toExpense, toExpenseInput } from "./workspace";

type Phase = "connecting" | "ready" | "offline";

// Set VITE_LOCAL_PLANNER=1 to plan in the browser even when the server is available.
const FORCE_LOCAL = import.meta.env.VITE_LOCAL_PLANNER === "1";

const SUGGESTIONS = [
  "Plan a trip from Raipur to Varanasi by road for 7 days and include must-visit stops on the way",
  "Plan my trip from Raipur to Jaipur and back to Delhi",
  "2 days in Varanasi with temples and food, budget ₹6000",
  "What is Varanasi famous for?",
  "Best food and shopping in Jaipur",
  "Spent ₹450 on lunch and ₹200 on auto",
];

const newId = () => `m${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
const isMobile = () => window.innerWidth <= 900;

const latestArtifact = (messages: ChatMessage[]): Artifact | null =>
  [...messages].reverse().find((m) => m.artifact)?.artifact ?? null;

/** City names a plan covers, used to find matching guides. */
const cityNames = (artifact: Artifact | null): string[] => {
  if (!artifact) return [];
  return artifact.extras
    ? artifact.extras.routeLabel.split(" → ")
    : [artifact.itinerary.title.split(" in ")[0]];
};

export default function App() {
  const initial = useRef(newChatRecord()).current;

  const [phase, setPhase] = useState<Phase>("connecting");
  const [user, setUser] = useState<ApiUser | null>(null);
  const [notice, setNotice] = useState<{ text: string; retry?: boolean } | null>(null);
  const [chats, setChats] = useState<ChatRecord[]>([initial]);
  const [activeId, setActiveId] = useState(initial.id);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [expenses, setExpenses] = useState<Expense[]>([]);
  const [busy, setBusy] = useState(false);
  const [panelOpen, setPanelOpen] = useState(false);
  const [tab, setTab] = useState<PanelTab>("trip");
  const [panelArtifact, setPanelArtifact] = useState<Artifact | null>(null);
  const [guideFocus, setGuideFocus] = useState<string | null>(null);
  const [sidebarOpen, setSidebarOpen] = useState(() => !isMobile());
  const [profileOpen, setProfileOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  // Bumped when the API's guides replace the built-in ones, so the panel redraws.
  const [, setGuideVersion] = useState(0);

  const brief = useRef<TripBrief | null>(null);
  const route = useRef<RouteRequest | null>(null);
  const budgetRef = useRef<number | null>(null);
  const expensesRef = useRef<Expense[]>([]);
  const scroller = useRef<HTMLDivElement>(null);
  const session = useRef(0);
  const streamAbort = useRef<AbortController | null>(null);
  // The last event seen per run, so a paused run continues the stream where it stopped.
  const runSeq = useRef(new Map<string, number>());

  // Latest values for handlers that run outside of a render.
  const chatsRef = useRef(chats);
  const activeIdRef = useRef(activeId);
  const messagesRef = useRef(messages);
  const busyRef = useRef(busy);
  const userRef = useRef(user);
  chatsRef.current = chats;
  activeIdRef.current = activeId;
  messagesRef.current = messages;
  busyRef.current = busy;
  userRef.current = user;
  const phaseRef = useRef(phase);
  phaseRef.current = phase;

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [messages]);

  // Mirror the live conversation into its history entry.
  useEffect(() => {
    setChats((list) =>
      list.map((c) => {
        if (c.id !== activeId) return c;
        const firstUser = messages.find((m) => m.role === "user");
        const changed = messages !== c.messages || expenses !== c.expenses;
        return {
          ...c,
          messages,
          expenses,
          brief: brief.current,
          route: route.current,
          title: c.title === DEFAULT_TITLE && firstUser ? titleFrom(firstUser.text) : c.title,
          updatedAt: changed ? Date.now() : c.updatedAt,
        };
      }),
    );
  }, [messages, expenses, activeId]);

  // The conversation text is only kept in this browser for now; titles and expenses sync.
  useEffect(() => {
    if (phase !== "ready" || !user) return;
    const timer = window.setTimeout(() => saveTranscripts(user.id, chats, activeId), 300);
    return () => window.clearTimeout(timer);
  }, [chats, activeId, user, phase]);

  const fail = useCallback((error: unknown, what: string) => {
    if (error instanceof ApiUnreachable) {
      setNotice({ text: "Can't reach the Pathik server, so this isn't being saved." });
    } else if (error instanceof ApiProblem && error.status === 401) {
      setNotice({ text: "Your session expired. Reload the page to continue." });
    } else {
      setNotice({ text: `${what} ${error instanceof Error ? error.message : ""}`.trim() });
    }
  }, []);

  const patch = useCallback((id: string, update: (m: ChatMessage) => ChatMessage) => {
    setMessages((all) => all.map((m) => (m.id === id ? update(m) : m)));
  }, []);

  const commitExpenses = useCallback((next: Expense[]) => {
    expensesRef.current = next;
    setExpenses(next);
  }, []);

  const loadExpenses = useCallback(
    async (id: string) => {
      try {
        const items = (await listExpenses(id)).items.map(toExpense);
        setChats((list) =>
          list.map((c) => (c.id === id ? { ...c, expenses: items, expensesLoaded: true } : c)),
        );
        // The same array goes to both places, so loading is not mistaken for an edit.
        if (activeIdRef.current === id) commitExpenses(items);
      } catch (error) {
        fail(error, "Couldn't load this chat's expenses.");
      }
    },
    [commitExpenses, fail],
  );

  const openExpenses = useCallback(() => {
    setTab("expenses");
    setPanelOpen(true);
  }, []);

  const openGuide = useCallback((id: string) => {
    setGuideFocus(id);
    setTab("guide");
    setPanelOpen(true);
  }, []);

  const openTrip = useCallback((artifact: Artifact) => {
    setPanelArtifact(artifact);
    setTab("trip");
    setPanelOpen(true);
  }, []);

  /** Reads a server run's events into the assistant message `replyId`. */
  const followRun = useCallback(
    async (
      chatId: string,
      runId: string,
      replyId: string,
      run: number,
      signal: AbortSignal,
      after = 0,
    ) => {
      try {
        for await (const event of streamRun(chatId, runId, signal, after)) {
          if (session.current !== run) return;
          runSeq.current.set(runId, event.seq);
          const data = event.data;
          if (event.type === "step" && data.status === "running") {
            const step = { id: String(data.id), label: String(data.label) };
            patch(replyId, (m) =>
              m.steps.some((s) => s.id === step.id) ? m : { ...m, steps: [...m.steps, step] },
            );
          } else if (event.type === "text.delta") {
            patch(replyId, (m) => ({ ...m, text: m.text + String(data.delta) }));
          } else if (event.type === "artifact") {
            const summary = data.artifact as { id: string };
            const loaded = toArtifact(await getArtifact(summary.id));
            if (session.current !== run) return;
            route.current = loaded.request;
            brief.current = null;
            budgetRef.current = loaded.artifact.itinerary.budget_inr ?? null;
            patch(replyId, (m) => ({ ...m, artifact: loaded.artifact, artifactId: loaded.id }));
            openTrip(loaded.artifact);
          } else if (event.type === "interrupt.clarify") {
            const form = data as unknown as {
              interrupt_id: string;
              round: number;
              title: string;
              questions: ClarifyQuestion[];
            };
            patch(replyId, (m) => ({
              ...m,
              interrupt: {
                interruptId: form.interrupt_id,
                round: form.round,
                title: form.title,
                questions: form.questions,
              },
            }));
          } else if (event.type === "expense.logged") {
            const summary = data.summary as { total_inr: number; count: number };
            if (summary.count > 0) {
              patch(replyId, (m) => ({
                ...m,
                expenseCard: { total: summary.total_inr, count: summary.count },
              }));
            }
            void loadExpenses(chatId);
            if (data.show) openExpenses();
          } else if (event.type === "guide") {
            patch(replyId, (m) => ({
              ...m,
              guideCard: { id: String(data.city_id), name: String(data.name) },
            }));
            openGuide(String(data.city_id));
          } else if (event.type === "run.completed") {
            const status = String(data.status);
            patch(replyId, (m) => ({
              ...m,
              done: true,
              text:
                m.text ||
                (status === "cancelled"
                  ? "Stopped."
                  : status === "failed"
                    ? "Something went wrong while planning. Please try again."
                    : ""),
            }));
          }
        }
      } catch (error) {
        if (session.current !== run) return;
        fail(error, "Lost the connection to the planner.");
        patch(replyId, (m) => ({
          ...m,
          done: true,
          text: m.text || "I lost the connection while planning. Reopen this chat to see the result.",
        }));
      }
    },
    [patch, openTrip, openExpenses, openGuide, loadExpenses, fail],
  );

  /** Answers the question a paused run is waiting on, then follows the rest of the run. */
  const answerClarify = useCallback(
    async (message: ChatMessage, answers: Record<string, string | number>) => {
      const chatId = activeIdRef.current;
      const form = message.interrupt;
      if (!message.runId || !form) return;
      const run = session.current;
      try {
        await resumeRun(chatId, message.runId, {
          interrupt_id: form.interruptId,
          type: "clarify",
          answers,
        });
      } catch (error) {
        fail(error, "Couldn't send your answer.");
        return;
      }
      patch(message.id, (m) => ({ ...m, interrupt: undefined, done: false }));
      setBusy(true);
      const controller = new AbortController();
      streamAbort.current = controller;
      await followRun(
        chatId,
        message.runId,
        message.id,
        run,
        controller.signal,
        runSeq.current.get(message.runId) ?? 0,
      );
      if (session.current === run) setBusy(false);
    },
    [fail, followRun, patch],
  );

  /**
   * Brings a chat opened from history up to date with the server: plan messages written in another
   * browser appear, a plan that finished while the chat was closed shows its result, and a run
   * that is still going is followed again from its first event.
   */
  const syncMessages = useCallback(
    async (chatId: string) => {
      try {
        const { items } = await listMessages(chatId);
        if (items.length === 0 || activeIdRef.current !== chatId || busyRef.current) return;
        const local = chatsRef.current.find((c) => c.id === chatId)?.messages ?? [];
        const haveLocally = new Set(local.filter((m) => m.artifact).map((m) => m.artifactId));
        const wanted = new Set(
          items.flatMap((m) => {
            const id = artifactIdOf(m);
            return id && !haveLocally.has(id) ? [id] : [];
          }),
        );
        const latestId = [...items].reverse().map(artifactIdOf).find((id) => id !== undefined);
        if (latestId) wanted.add(latestId);
        const loaded = new Map<string, LoadedArtifact>();
        await Promise.all(
          [...wanted].map(async (id) => loaded.set(id, toArtifact(await getArtifact(id)))),
        );
        if (activeIdRef.current !== chatId || busyRef.current) return;

        const merged = mergeMessages(local, items.map((m) => toChatMessage(m, loaded)));
        setChats((list) => list.map((c) => (c.id === chatId ? { ...c, messages: merged } : c)));
        setMessages(merged);
        const latest = latestId ? loaded.get(latestId) : undefined;
        if (latest) {
          route.current = latest.request;
          brief.current = null;
          budgetRef.current = latest.artifact.itinerary.budget_inr ?? null;
        }

        const last = items[items.length - 1];
        if (last.role === "assistant" && last.status === "streaming" && last.run_id) {
          const run = session.current;
          const controller = new AbortController();
          streamAbort.current = controller;
          patch(last.id, (m) => ({ ...m, text: "", steps: [], done: false }));
          setBusy(true);
          await followRun(chatId, last.run_id, last.id, run, controller.signal);
          if (session.current === run) setBusy(false);
        }
      } catch (error) {
        fail(error, "Couldn't load this chat's messages.");
      }
    },
    [fail, followRun, patch],
  );

  /** Loads a chat into the live conversation, stopping anything still running. */
  const applyChat = useCallback(
    (chat: ChatRecord) => {
      const leaving = activeIdRef.current;
      const wasBusy = busyRef.current;
      session.current += 1;
      streamAbort.current?.abort();
      brief.current = chat.brief;
      route.current = chat.route;
      budgetRef.current = latestArtifact(chat.messages)?.itinerary.budget_inr ?? null;
      expensesRef.current = chat.expenses;
      setChats((list) =>
        list
          .map((c) =>
            wasBusy && c.id === leaving && c.id !== chat.id
              ? {
                  ...c,
                  messages: c.messages.map((m) =>
                    m.done ? m : { ...m, done: true, text: m.text || "Planning was interrupted." },
                  ),
                }
              : c,
          )
          // Chats that never got a message are not worth keeping around.
          .filter((c) => c.id === chat.id || !isEmptyChat(c)),
      );
      setMessages(chat.messages);
      setExpenses(chat.expenses);
      setActiveId(chat.id);
      activeIdRef.current = chat.id;
      busyRef.current = false;
      setBusy(false);
      setPanelOpen(false);
      setPanelArtifact(null);
      setGuideFocus(null);
      if (chat.persisted && !chat.expensesLoaded) void loadExpenses(chat.id);
      if (chat.persisted) void syncMessages(chat.id);
    },
    [loadExpenses, syncMessages],
  );

  const newChat = useCallback(() => {
    const current = chatsRef.current.find((c) => c.id === activeIdRef.current);
    if (current && isEmptyChat(current) && messagesRef.current.length === 0) {
      setSidebarOpen(!isMobile());
      return;
    }
    const fresh = newChatRecord();
    setChats((list) => [fresh, ...list]);
    applyChat(fresh);
    setSidebarOpen(!isMobile());
  }, [applyChat]);

  const openChat = useCallback(
    (id: string) => {
      const target = chatsRef.current.find((c) => c.id === id);
      if (!target || id === activeIdRef.current) {
        if (isMobile()) setSidebarOpen(false);
        return;
      }
      applyChat(target);
      if (isMobile()) setSidebarOpen(false);
    },
    [applyChat],
  );

  const deleteChat = useCallback(
    async (id: string) => {
      const target = chatsRef.current.find((c) => c.id === id);
      if (!target || !window.confirm(`Delete “${target.title}”? This can't be undone.`)) return;
      if (target.persisted) {
        try {
          await deleteChatOnServer(id);
        } catch (error) {
          // Already gone on the server counts as deleted.
          if (!(error instanceof ApiProblem && error.status === 404)) {
            fail(error, "Couldn't delete that chat.");
            return;
          }
        }
      }
      const rest = chatsRef.current.filter((c) => c.id !== id);
      if (id !== activeIdRef.current) {
        setChats(rest);
        return;
      }
      const next = [...rest].sort((a, b) => b.updatedAt - a.updatedAt).find((c) => !isEmptyChat(c));
      const target2 = next ?? newChatRecord();
      setChats(next ? rest : [target2, ...rest]);
      applyChat(target2);
    },
    [applyChat, fail],
  );

  const connect = useCallback(() => {
    let cancelled = false;
    setPhase("connecting");
    setNotice(null);
    loadWorkspace().then(
      ({ user: me, chats: saved, store }) => {
        if (cancelled) return;
        setUser(me);
        void (async () => {
          try {
            for (const city of (await listCities()).items) applyApiGuide(await getGuide(city.id));
            setGuideVersion((v) => v + 1);
          } catch {
            // The built-in prototype guides stay in place.
          }
        })();
        setPhase("ready");
        const current = chatsRef.current.find((c) => c.id === activeIdRef.current);
        // A conversation started while offline stays open and is saved with its next message.
        if (current && !current.persisted && !isEmptyChat(current)) {
          setChats([current, ...saved]);
          return;
        }
        const resume = saved.find((c) => c.id === store.activeId);
        if (resume) {
          setChats(saved);
          applyChat(resume);
          setSidebarOpen(!isMobile() && resume.messages.length === 0);
        } else {
          setChats([current ?? newChatRecord(), ...saved]);
        }
      },
      (error: unknown) => {
        if (cancelled) return;
        setPhase("offline");
        setNotice({
          text:
            error instanceof ApiUnreachable
              ? "Can't reach the Pathik server. You can still plan trips, but chats and expenses won't be saved."
              : `Couldn't start a session: ${error instanceof Error ? error.message : "unknown error"}`,
          retry: true,
        });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [applyChat]);

  useEffect(() => connect(), [connect]);

  const saveName = useCallback(async (name: string) => {
    setUser(await renameMe(name));
    setProfileOpen(false);
  }, []);

  const eraseAccount = useCallback(async () => {
    const id = userRef.current?.id;
    await deleteMe();
    if (id) clearTranscripts(id);
    window.location.reload();
  }, []);

  /**
   * Makes sure the active chat exists on the server. A draft is created on its first message,
   * carrying over anything logged while offline. Returns null when it has to stay local.
   */
  const ensurePersisted = useCallback(
    async (text: string): Promise<string | null> => {
      const id = activeIdRef.current;
      const chat = chatsRef.current.find((c) => c.id === id);
      if (!chat) return null;
      if (chat.persisted) return id;
      if (!userRef.current) return null;
      try {
        const created = await createChat(
          (chat.title !== DEFAULT_TITLE ? chat.title : titleFrom(text)).slice(0, 80),
        );
        let saved = chat.expenses;
        for (let i = 0; i < chat.expenses.length; i += 20) {
          const out = await addExpenses(
            created.id,
            chat.expenses.slice(i, i + 20).map(toExpenseInput),
          );
          if (i === 0) saved = [];
          saved = [...saved, ...out.items.map(toExpense)];
        }
        setChats((list) =>
          list.map((c) =>
            c.id === id
              ? {
                  ...c,
                  id: created.id,
                  title: created.title,
                  persisted: true,
                  expensesLoaded: true,
                  expenses: saved,
                }
              : c,
          ),
        );
        if (activeIdRef.current === id) {
          activeIdRef.current = created.id;
          setActiveId(created.id);
          if (saved !== chat.expenses) commitExpenses(saved);
        }
        return created.id;
      } catch (error) {
        fail(error, "Couldn't save this chat.");
        return null;
      }
    },
    [commitExpenses, fail],
  );

  const removeExpense = useCallback(
    async (expenseId: string) => {
      const chatId = activeIdRef.current;
      const persisted = chatsRef.current.find((c) => c.id === chatId)?.persisted;
      commitExpenses(expensesRef.current.filter((e) => e.id !== expenseId));
      if (!persisted) return;
      try {
        await deleteExpense(chatId, expenseId);
      } catch (error) {
        if (error instanceof ApiProblem && error.status === 404) return;
        fail(error, "Couldn't delete that expense.");
        void loadExpenses(chatId);
      }
    },
    [commitExpenses, fail, loadExpenses],
  );

  const editExpense = useCallback(
    async (expenseId: string, changes: { amount?: number; note?: string }) => {
      const chatId = activeIdRef.current;
      if (!chatsRef.current.find((c) => c.id === chatId)?.persisted) return;
      try {
        const out = await patchExpense(chatId, expenseId, {
          amount_inr: changes.amount,
          note: changes.note,
        });
        const updated = toExpense(out.item);
        commitExpenses(expensesRef.current.map((e) => (e.id === expenseId ? updated : e)));
      } catch (error) {
        fail(error, "Couldn't edit that expense.");
        void loadExpenses(chatId);
      }
    },
    [commitExpenses, fail, loadExpenses],
  );

  /** Applies manual edits to the plan on screen; the server stores them as a new version. */
  const editPlan = useCallback(
    async (artifact: Artifact, operations: EditOperation[]) => {
      if (!artifact.id || artifact.version === undefined) return;
      setEditing(true);
      try {
        const out = await patchArtifact(artifact.id, artifact.version, operations);
        const loaded = toArtifact(out.artifact);
        // Messages that showed the old version now show the new one; the old one stays on the server.
        setMessages((all) =>
          all.map((m) =>
            m.artifactId === artifact.id
              ? { ...m, artifact: loaded.artifact, artifactId: loaded.id }
              : m,
          ),
        );
        route.current = loaded.request;
        budgetRef.current = loaded.artifact.itinerary.budget_inr ?? null;
        setPanelArtifact(loaded.artifact);
        setNotice(out.warnings.length > 0 ? { text: out.warnings.join(" ") } : null);
      } catch (error) {
        if (error instanceof ApiProblem && error.code === "stale_version") {
          setNotice({ text: "This plan was changed elsewhere, so I reloaded the latest version." });
          void syncMessages(activeIdRef.current);
        } else {
          fail(error, "Couldn't apply that edit.");
        }
      } finally {
        setEditing(false);
      }
    },
    [fail, syncMessages],
  );

  const runExpenseIntent = useCallback(
    async (
      intent: ExpenseIntent,
      text: string,
      run: number,
    ): Promise<Pick<ChatMessage, "text" | "expenseCard"> | null> => {
      const budget = budgetRef.current;
      const card = (list: Expense[]) =>
        list.length > 0 ? { total: summarize(list).total, count: list.length } : undefined;

      if (intent.type === "add") {
        const chatId = await ensurePersisted(text);
        if (session.current !== run) return null;
        let added: Expense[];
        if (chatId) {
          try {
            added = (await addExpenses(chatId, intent.items.map(toExpenseInput))).items.map(
              toExpense,
            );
          } catch (error) {
            fail(error, "Couldn't save that expense.");
            return { text: "I couldn't save that expense, so nothing was logged. Please try again." };
          }
          if (session.current !== run) {
            // Saved, but the user has moved on; reload this chat's expenses when it is reopened.
            setChats((list) => list.map((c) => (c.id === chatId ? { ...c, expensesLoaded: false } : c)));
            return null;
          }
        } else {
          const now = new Date().toISOString();
          added = intent.items.map((item) => ({ ...item, id: newExpenseId(), createdAt: now }));
        }
        const next = [...expensesRef.current, ...added];
        commitExpenses(next);
        const logged = added.map(describeExpense).join(", ");
        const categories = [...new Set(added.map((e) => CATEGORY_META[e.category].label))];
        return {
          text: `Logged ${logged} (${categories.join(", ")}). ${budgetLine(summarize(next).total, budget)}`,
          expenseCard: card(next),
        };
      }

      const current = expensesRef.current;
      if (intent.type === "undo") {
        const last = current[current.length - 1];
        if (!last) return { text: "There are no expenses to remove yet." };
        const chatId = activeIdRef.current;
        if (chatsRef.current.find((c) => c.id === chatId)?.persisted) {
          try {
            await deleteExpense(chatId, last.id);
          } catch (error) {
            if (!(error instanceof ApiProblem && error.status === 404)) {
              fail(error, "Couldn't remove that expense.");
              return { text: "I couldn't remove that expense. Please try again." };
            }
          }
          if (session.current !== run) return null;
        }
        const next = expensesRef.current.filter((e) => e.id !== last.id);
        commitExpenses(next);
        const rest = next.length > 0 ? ` ${budgetLine(summarize(next).total, budget)}` : "";
        return {
          text: `Removed ${describeExpense(last)}.${rest}`,
          expenseCard: card(next),
        };
      }

      if (current.length === 0) {
        return {
          text: "You haven't logged any expenses yet. Tell me what you spend, like “spent 450 on lunch at LMB” or “paid 200 for auto and 150 for chai on day 2”.",
        };
      }
      openExpenses();
      return {
        text: `${budgetLine(summarize(current).total, budget)} I've opened the breakdown on the right.`,
        expenseCard: card(current),
      };
    },
    [commitExpenses, openExpenses, ensurePersisted, fail],
  );

  const send = useCallback(
    async (text: string) => {
      if (phaseRef.current === "connecting") return;
      // The sidebar gets out of the way once a conversation starts.
      if (messagesRef.current.length === 0) setSidebarOpen(false);
      const run = session.current;
      const replyId = newId();
      const userMessage: ChatMessage = { id: newId(), role: "user", text, steps: [], done: true };

      setMessages((all) => [
        ...all,
        userMessage,
        { id: replyId, role: "assistant", text: "", steps: [], done: false },
      ]);
      setBusy(true);

      const chatId = await ensurePersisted(text);
      if (session.current !== run) return;

      // With a server session every message goes to the server: it plans trips, logs expenses and
      // answers guide questions. Without one (offline) the browser handles it as before.
      if (!chatId || FORCE_LOCAL) {
        const intent = detectExpenseIntent(text);
        if (intent) {
          try {
            const reply = await runExpenseIntent(intent, text, run);
            if (reply && session.current === run) {
              patch(replyId, (m) => ({ ...m, ...reply, done: true }));
            }
          } finally {
            if (session.current === run) setBusy(false);
          }
          return;
        }
      }

      if (chatId && !FORCE_LOCAL) {
        let reply = replyId;
        try {
          const started = await sendMessage(chatId, text);
          if (session.current !== run) return;
          reply = started.assistant_message_id;
          // The server's ids are the durable ones, so adopt them.
          setMessages((all) =>
            all.map((m) =>
              m.id === userMessage.id
                ? { ...m, id: started.user_message.id }
                : m.id === replyId
                  ? { ...m, id: started.assistant_message_id, runId: started.run_id }
                  : m,
            ),
          );
          const controller = new AbortController();
          streamAbort.current = controller;
          await followRun(chatId, started.run_id, reply, run, controller.signal);
        } catch (error) {
          if (session.current === run) {
            const detail = error instanceof ApiProblem ? error.message : "I couldn't reach the planner. Please try again.";
            patch(reply, (m) => ({ ...m, done: true, text: m.text || detail }));
            if (!(error instanceof ApiProblem)) fail(error, "Couldn't send that.");
          }
        } finally {
          if (session.current === run) {
            patch(reply, (m) => ({ ...m, done: true }));
            setBusy(false);
          }
        }
        return;
      }
      let pendingBrief: TripBrief | null = null;
      let pendingRoute: RouteRequest | null = null;
      try {
        for await (const event of localPlanner.send(text, {
          brief: brief.current,
          route: route.current,
        })) {
          if (session.current !== run) return;
          if (event.type === "brief") {
            pendingBrief = event.brief;
          } else if (event.type === "route") {
            pendingRoute = event.request;
          } else if (event.type === "guide") {
            patch(replyId, (m) => ({ ...m, guideCard: { id: event.cityId, name: event.cityName } }));
            openGuide(event.cityId);
          } else if (event.type === "step") {
            patch(replyId, (m) => ({
              ...m,
              steps: [...m.steps, { id: event.id, label: event.label }],
            }));
          } else if (event.type === "text") {
            patch(replyId, (m) => ({ ...m, text: m.text + event.delta }));
          } else {
            const artifact: Artifact = {
              itinerary: event.itinerary,
              validation: event.validation,
              extras: event.extras,
            };
            // Only the plan that actually completed becomes the context for follow-ups.
            if (pendingRoute) {
              route.current = pendingRoute;
              brief.current = null;
            } else if (pendingBrief) {
              brief.current = pendingBrief;
              route.current = null;
            }
            budgetRef.current = event.itinerary.budget_inr ?? null;
            patch(replyId, (m) => ({ ...m, artifact }));
            openTrip(artifact);
          }
        }
      } catch {
        patch(replyId, (m) => ({
          ...m,
          text: "Something went wrong while planning. Please try again.",
        }));
      } finally {
        if (session.current === run) {
          patch(replyId, (m) => ({ ...m, done: true }));
          setBusy(false);
        }
      }
    },
    [patch, openTrip, openGuide, runExpenseIntent, ensurePersisted, followRun, fail],
  );

  const latest = latestArtifact(messages);
  const shown = panelArtifact ?? latest;
  const budget = latest?.itinerary.budget_inr ?? null;
  const guideCityIds = [
    ...new Set(
      [...cityNames(shown).map((n) => findGuide(n)?.id), guideFocus].filter(
        (id): id is string => !!id,
      ),
    ),
  ];
  const showPanel =
    panelOpen &&
    (shown !== null || expenses.length > 0 || tab === "expenses" || guideCityIds.length > 0);
  const empty = messages.length === 0;
  const connecting = phase === "connecting";
  const activeChat = chats.find((c) => c.id === activeId);
  const activeTitle = activeChat?.title ?? DEFAULT_TITLE;

  return (
    <>
      <div className="aurora" aria-hidden />
      <div className="app">
        <Sidebar
          open={sidebarOpen}
          onToggle={() => setSidebarOpen((v) => !v)}
          chats={chats}
          activeId={activeId}
          onNew={newChat}
          onOpen={openChat}
          onDelete={deleteChat}
          user={user}
          phase={phase}
          onProfile={() => setProfileOpen(true)}
        />

        <div className={`shell ${showPanel ? "with-panel" : ""}`}>
          <section className="chat">
            <header className="topbar">
              <div className="topbar-left">
                <button
                  type="button"
                  className="icon-btn menu-btn"
                  onClick={() => setSidebarOpen(true)}
                  aria-label="Open sidebar"
                >
                  <Menu size={18} aria-hidden />
                </button>
                <h1 className="chat-title">{empty ? "Pathik" : activeTitle}</h1>
              </div>
              <StatusPill />
            </header>

            {notice && (
              <div className="app-notice" role="status">
                <span>{notice.text}</span>
                {notice.retry && (
                  <button type="button" onClick={() => connect()}>
                    Retry
                  </button>
                )}
                <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss">
                  Dismiss
                </button>
              </div>
            )}

            <div className="scroller" ref={scroller}>
              {empty ? (
                <div className="welcome">
                  <h2 className="welcome-title">
                    Where to <em>next</em>?
                  </h2>
                  <p>
                    Tell me about your trip. I&apos;ll plan it and open the map on the right. During
                    the trip, tell me what you spend and I&apos;ll keep track.
                  </p>
                  {activeChat?.persisted && (
                    <p className="orphan-note">
                      This chat has no messages saved on the server, only its title and expenses.
                      Older conversations from before accounts existed are not shown here.
                    </p>
                  )}
                  <div className="suggestions">
                    {SUGGESTIONS.map((s) => (
                      <button
                        key={s}
                        type="button"
                        disabled={busy || connecting}
                        onClick={() => void send(s)}
                      >
                        {s}
                      </button>
                    ))}
                  </div>
                </div>
              ) : (
                <div className="thread">
                  {messages.map((m) => (
                    <MessageView
                      key={m.id}
                      message={m}
                      panelItineraryId={showPanel ? (shown?.itinerary.id ?? null) : null}
                      onOpen={openTrip}
                      onOpenExpenses={openExpenses}
                      onOpenGuide={openGuide}
                      onAnswer={(message, answers) => void answerClarify(message, answers)}
                    />
                  ))}
                </div>
              )}
            </div>

            <div className="dock">
              <Composer busy={busy || connecting} onSend={(t) => void send(t)} />
              <p className="disclaimer">
                Estimates come from public map data and rough assumptions. Your chats, plans and
                expenses are saved to your Pathik account.
              </p>
            </div>
          </section>

          {showPanel && (
            <ArtifactPanel
              artifact={shown}
              tab={tab}
              onTab={setTab}
              expenses={expenses}
              budget={budget}
              onDeleteExpense={(id) => void removeExpense(id)}
              onEditExpense={(id, changes) => void editExpense(id, changes)}
              onEdit={(operations) => shown && void editPlan(shown, operations)}
              editing={editing}
              onAsk={(t) => void send(t)}
              onClose={() => setPanelOpen(false)}
              guideCityIds={guideCityIds}
              guideFocusId={guideFocus}
            />
          )}
        </div>
      </div>

      {profileOpen && user && (
        <ProfileDialog
          user={user}
          onSave={saveName}
          onDelete={eraseAccount}
          onClose={() => setProfileOpen(false)}
        />
      )}
    </>
  );
}
