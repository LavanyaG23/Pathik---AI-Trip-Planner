import { type FormEvent, useState } from "react";
import type { PendingClarify } from "./MessageView";

interface Props {
  form: PendingClarify;
  onSubmit: (answers: Record<string, string | number>) => void;
}

/** The questions a paused run needs answered before it can continue. */
export function ClarifyForm({ form, onSubmit }: Props) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      form.questions.map((q) => [q.id, q.default !== undefined ? String(q.default) : ""]),
    ),
  );
  const missing = form.questions.some((q) => q.required && !values[q.id]?.trim());

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (missing) return;
    const answers: Record<string, string | number> = {};
    for (const q of form.questions) {
      const raw = values[q.id]?.trim();
      if (!raw) continue;
      answers[q.id] = q.kind === "number" ? Number(raw) : raw;
    }
    onSubmit(answers);
  };

  return (
    <form className="clarify" onSubmit={submit} aria-label={form.title}>
      <strong>{form.title}</strong>
      <p className="clarify-note">The plan continues when you answer.</p>
      {form.questions.map((q) => (
        <label key={q.id}>
          {q.label}
          {q.required ? "" : " (optional)"}
          {q.kind === "choice" ? (
            <select
              value={values[q.id]}
              onChange={(e) => setValues({ ...values, [q.id]: e.target.value })}
            >
              <option value="">No preference</option>
              {q.options?.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          ) : (
            <input
              type={q.kind === "number" ? "number" : "text"}
              min={q.kind === "number" ? 1 : undefined}
              value={values[q.id]}
              onChange={(e) => setValues({ ...values, [q.id]: e.target.value })}
              required={q.required}
            />
          )}
        </label>
      ))}
      <button type="submit" className="cta small" disabled={missing}>
        Continue planning
      </button>
    </form>
  );
}
