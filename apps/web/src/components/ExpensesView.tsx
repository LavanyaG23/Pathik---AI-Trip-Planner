import { Check, Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { CATEGORY_META, type Expense, type ExpenseCategory, summarize } from "../expenses";
import { formatInr } from "../kinds";
import type { Itinerary } from "../types";

interface Props {
  expenses: Expense[];
  itinerary: Itinerary | null;
  budget: number | null;
  onDelete: (id: string) => void;
  onEdit?: (id: string, changes: { amount?: number; note?: string }) => void;
}

function plannedByDay(itinerary: Itinerary): Map<number, number> {
  return new Map(
    itinerary.days.map((d) => [
      d.day_number,
      d.stops.reduce((sum, s) => sum + (s.estimated_cost_inr ?? 0), 0),
    ]),
  );
}

export function ExpensesView({ expenses, itinerary, budget, onDelete, onEdit }: Props) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState({ note: "", amount: "" });
  if (expenses.length === 0) {
    return (
      <div className="exp-empty">
        <h3>No expenses yet</h3>
        <p>Tell me in the chat what you spend, for example:</p>
        <ul>
          <li>“Spent 450 on lunch at LMB”</li>
          <li>“Paid 200 for auto and 150 for chai on day 2”</li>
        </ul>
      </div>
    );
  }

  const summary = summarize(expenses);
  const pct = budget ? Math.min(100, (summary.total / budget) * 100) : 0;
  const over = budget !== null && summary.total > budget;
  const categories = (Object.entries(summary.byCategory) as [ExpenseCategory, number][]).sort(
    (a, b) => b[1] - a[1],
  );
  const planned = itinerary ? plannedByDay(itinerary) : null;
  const dayKeys = [...summary.byDay.keys()].sort((a, b) => (a ?? 99) - (b ?? 99));

  return (
    <div className="exp">
      <div className="exp-total">
        <span className="exp-label">Spent so far</span>
        <strong className={over ? "over" : ""}>{formatInr(summary.total)}</strong>
        {budget !== null && (
          <>
            <div className="meter" aria-hidden>
              <div className={over ? "over" : ""} style={{ width: `${pct}%` }} />
            </div>
            <span className="exp-label">
              {over
                ? `${formatInr(summary.total - budget)} over your ${formatInr(budget)} budget`
                : `${formatInr(budget - summary.total)} left of ${formatInr(budget)}`}
            </span>
          </>
        )}
      </div>

      <section>
        <h3>By category</h3>
        <ul className="cats">
          {categories.map(([category, value]) => {
            const { label, color, Icon } = CATEGORY_META[category];
            return (
              <li key={category}>
                <span className="cat-name">
                  <Icon size={14} style={{ color }} aria-hidden /> {label}
                </span>
                <span className="cat-bar" aria-hidden>
                  <span style={{ width: `${(value / summary.total) * 100}%`, background: color }} />
                </span>
                <span className="cat-val">{formatInr(value)}</span>
              </li>
            );
          })}
        </ul>
      </section>

      {planned && (
        <section>
          <h3>Actual vs planned</h3>
          <ul className="days-cmp">
            {dayKeys.map((day) => {
              const actual = summary.byDay.get(day) ?? 0;
              const plan = day === null ? null : (planned.get(day) ?? null);
              return (
                <li key={day ?? "none"}>
                  <span>{day === null ? "No day set" : `Day ${day}`}</span>
                  <span>
                    <strong>{formatInr(actual)}</strong>
                    {plan !== null && (
                      <small className={actual > plan ? "over" : ""}>
                        {" "}
                        / {formatInr(plan)} planned
                      </small>
                    )}
                  </span>
                </li>
              );
            })}
          </ul>
        </section>
      )}

      <section>
        <h3>Transactions</h3>
        <ul className="txns">
          {[...expenses].reverse().map((e) => {
            const { label, color, Icon } = CATEGORY_META[e.category];
            return (
              <li key={e.id}>
                <span className="txn-icon" style={{ color, borderColor: color }}>
                  <Icon size={14} aria-hidden />
                </span>
                <span className="txn-body">
                  {editingId === e.id ? (
                    <input
                      className="txn-input"
                      aria-label="Note"
                      value={draft.note}
                      maxLength={60}
                      onChange={(ev) => setDraft({ ...draft, note: ev.target.value })}
                    />
                  ) : (
                    <span className="txn-note">{e.note}</span>
                  )}
                  <small>
                    {label}
                    {e.day !== null && <> · Day {e.day}</>} ·{" "}
                    {new Date(e.createdAt).toLocaleString([], {
                      day: "numeric",
                      month: "short",
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </small>
                </span>
                {editingId === e.id ? (
                  <input
                    className="txn-input amount"
                    aria-label="Amount in rupees"
                    type="number"
                    min={1}
                    value={draft.amount}
                    onChange={(ev) => setDraft({ ...draft, amount: ev.target.value })}
                  />
                ) : (
                  <strong>{formatInr(e.amount)}</strong>
                )}
                {onEdit && (
                  <button
                    type="button"
                    className="icon-btn small"
                    aria-label={editingId === e.id ? `Save ${e.note}` : `Edit ${e.note}`}
                    onClick={() => {
                      if (editingId !== e.id) {
                        setEditingId(e.id);
                        setDraft({ note: e.note, amount: String(e.amount) });
                        return;
                      }
                      const amount = Number(draft.amount);
                      const note = draft.note.trim();
                      if (amount > 0 && note) onEdit(e.id, { amount, note });
                      setEditingId(null);
                    }}
                  >
                    {editingId === e.id ? <Check size={14} aria-hidden /> : <Pencil size={14} aria-hidden />}
                  </button>
                )}
                <button
                  type="button"
                  className="icon-btn small"
                  aria-label={`Delete ${e.note}`}
                  onClick={() => onDelete(e.id)}
                >
                  <Trash2 size={14} aria-hidden />
                </button>
              </li>
            );
          })}
        </ul>
      </section>
    </div>
  );
}
