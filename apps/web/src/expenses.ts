import {
  BedDouble,
  CircleDollarSign,
  Car,
  type LucideIcon,
  ShoppingBag,
  Ticket,
  Utensils,
} from "lucide-react";
import { formatInr } from "./kinds";

export type ExpenseCategory = "food" | "transport" | "stay" | "tickets" | "shopping" | "other";

export interface Expense {
  id: string;
  amount: number;
  category: ExpenseCategory;
  note: string;
  day: number | null;
  createdAt: string;
}

export type NewExpense = Omit<Expense, "id" | "createdAt">;

export const CATEGORY_META: Record<
  ExpenseCategory,
  { label: string; color: string; Icon: LucideIcon }
> = {
  food: { label: "Food", color: "#fb923c", Icon: Utensils },
  transport: { label: "Transport", color: "#7dd3fc", Icon: Car },
  stay: { label: "Stay", color: "#93c5fd", Icon: BedDouble },
  tickets: { label: "Tickets", color: "#a78bfa", Icon: Ticket },
  shopping: { label: "Shopping", color: "#5eead4", Icon: ShoppingBag },
  other: { label: "Other", color: "#94a3b8", Icon: CircleDollarSign },
};

export type ExpenseIntent =
  | { type: "add"; items: NewExpense[] }
  | { type: "show" }
  | { type: "undo" };

const CATEGORY_WORDS: [ExpenseCategory, RegExp][] = [
  [
    "food",
    /\b(breakfast|lunch|dinner|snacks?|tea|chai|coffee|lassi|thali|kachori|meal|food|juice|ice ?cream|restaurant|cafe|dhaba|biryani|sweets?|eat|ate)\b/i,
  ],
  [
    "transport",
    /\b(auto|rickshaw|cab|taxi|uber|ola|rapido|bus|train|metro|fuel|petrol|diesel|parking|toll|flight|ride|boat|ferry|transport)\b/i,
  ],
  ["stay", /\b(hotel|room|stay|hostel|lodge|homestay|resort|airbnb|check-?in)\b/i],
  ["tickets", /\b(tickets?|entry|entrance|fees?|admission|museum|pass|guide|show)\b/i],
  [
    "shopping",
    /\b(bought|shopping|saree|sarees|souvenirs?|gifts?|silk|shirt|bag|market|bazaar|jutti|juttis)\b/i,
  ],
];

const EXPENSE_VERBS = /\b(spent|paid|bought|gave|ordered|expense|expenses)\b|\bcost me\b/i;
const UNDO = /\b(undo|delete|remove|cancel)\b.*\b(last|previous|recent)\b|^\s*undo\b/i;
const SHOW =
  /\bexpenses?\b|how much\b.*\b(spent|spend)\b|\bwhat\b.*\bspent\b|\btotal (spent|spending)\b|\bspending\b/i;

function parseAmount(clause: string): number | null {
  const prefixed = clause.match(/(?:₹|rs\.?\s*|inr\s*)\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?/i);
  const suffixed = clause.match(/(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?\s*(?:rs\b|rupees?|inr\b|₹)/i);
  const bare = clause.match(/\b(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?\b(?!\s*(?:days?|nights?|people|persons?|pax))/i);
  const match = prefixed ?? suffixed ?? bare;
  if (!match) return null;
  const base = Number(match[1].replace(/,/g, ""));
  if (!Number.isFinite(base)) return null;
  const value = match[2] ? base * 1000 : base;
  return value > 0 && value < 10_000_000 ? Math.round(value * 100) / 100 : null;
}

function tidyNote(text: string): string {
  return text
    .replace(/\b(?:on\s+)?day\s*\d+\b/gi, "")
    .replace(/\btoday\b|\byesterday\b/gi, "")
    .replace(/(?:₹|rs\.?|inr)\s*\d[\d,]*(?:\.\d+)?\s*(?:k|thousand)?/gi, "")
    .replace(/\d[\d,]*(?:\.\d+)?\s*(?:k|thousand)?\s*(?:rs\b|rupees?|inr\b|₹)?/gi, "")
    .replace(EXPENSE_VERBS, "")
    .replace(/\b(i|just|also|then|me|my|the|a|an)\b/gi, " ")
    .replace(/\s+/g, " ")
    .replace(/(?:\b(?:on|for|at|in)\s*)+$/i, "")
    .replace(/[.!?\s]+$/g, "")
    .trim();
}

function cleanNote(clause: string): string {
  const target = clause.match(/\b(?:on|for)\s+(.+)$/i);
  const note = (target ? tidyNote(target[1]) : "") || tidyNote(clause);
  if (!note) return "Expense";
  const capped = note.slice(0, 60);
  return capped.charAt(0).toUpperCase() + capped.slice(1);
}

function categorize(text: string): ExpenseCategory {
  for (const [category, pattern] of CATEGORY_WORDS) {
    if (pattern.test(text)) return category;
  }
  return "other";
}

export function detectExpenseIntent(text: string): ExpenseIntent | null {
  if (UNDO.test(text) && /\bexpenses?\b|\bundo\b/i.test(text)) return { type: "undo" };

  const messageDay = text.match(/\bday\s*(\d+)\b/i);
  const clauses = text.split(/,\s+|\s+and\s+|;|\s\+\s/i);
  const items: NewExpense[] = [];
  if (EXPENSE_VERBS.test(text)) {
    for (const clause of clauses) {
      const amount = parseAmount(clause.replace(/\bday\s*\d+\b/gi, ""));
      if (amount === null) continue;
      const own = clause.match(/\bday\s*(\d+)\b/i) ?? messageDay;
      const note = cleanNote(clause);
      items.push({
        amount,
        category: categorize(`${note} ${clause}`),
        note,
        day: own ? Number(own[1]) : null,
      });
    }
  }
  if (items.length > 0) return { type: "add", items };
  if (SHOW.test(text) && parseAmount(text.replace(/\bday\s*\d+\b/gi, "")) === null) {
    return { type: "show" };
  }
  return null;
}

export interface ExpenseSummary {
  total: number;
  byCategory: Partial<Record<ExpenseCategory, number>>;
  byDay: Map<number | null, number>;
}

export function summarize(expenses: Expense[]): ExpenseSummary {
  const summary: ExpenseSummary = { total: 0, byCategory: {}, byDay: new Map() };
  for (const e of expenses) {
    summary.total += e.amount;
    summary.byCategory[e.category] = (summary.byCategory[e.category] ?? 0) + e.amount;
    summary.byDay.set(e.day, (summary.byDay.get(e.day) ?? 0) + e.amount);
  }
  return summary;
}

export function budgetLine(total: number, budget: number | null): string {
  if (budget === null) return `Total spent so far: ${formatInr(total)}.`;
  const pct = Math.round((total / budget) * 100);
  if (total > budget) {
    return `Total spent: ${formatInr(total)}. That's ${formatInr(total - budget)} over your ${formatInr(budget)} budget.`;
  }
  return `Total spent: ${formatInr(total)} of ${formatInr(budget)} (${pct}%). ${formatInr(budget - total)} left.`;
}

export const describeExpense = (e: Pick<Expense, "amount" | "note">): string =>
  `${formatInr(e.amount)} for ${e.note.charAt(0).toLowerCase()}${e.note.slice(1)}`;

export function newExpenseId(): string {
  return `e${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
}
