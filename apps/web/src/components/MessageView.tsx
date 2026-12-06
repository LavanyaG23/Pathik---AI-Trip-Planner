import { BookOpen, Check, ChevronRight, Loader2, MapPinned, Wallet } from "lucide-react";
import type { ValidationResult } from "../api";
import { formatInr } from "../kinds";
import { ClarifyForm } from "./ClarifyForm";
import type { Itinerary, TripExtras } from "../types";

export interface ChatStep {
  id: string;
  label: string;
}

export interface Artifact {
  /** Server id and version, set for stored plans (edits need them). */
  id?: string;
  version?: number;
  itinerary: Itinerary;
  validation: ValidationResult | null;
  extras?: TripExtras;
}

export interface ClarifyQuestion {
  id: string;
  label: string;
  kind: string;
  required?: boolean;
  default?: string | number;
  options?: { value: string; label: string }[];
}

/** A question the planner paused on; answering it resumes the same run. */
export interface PendingClarify {
  interruptId: string;
  round: number;
  title: string;
  questions: ClarifyQuestion[];
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  steps: ChatStep[];
  done: boolean;
  artifact?: Artifact;
  /** Set when the plan is stored on the server. */
  artifactId?: string;
  /** Set when a server run produced this message. */
  runId?: string;
  interrupt?: PendingClarify;
  expenseCard?: { total: number; count: number };
  guideCard?: { id: string; name: string };
}

interface Props {
  message: ChatMessage;
  panelItineraryId: string | null;
  onOpen: (artifact: Artifact) => void;
  onOpenExpenses: () => void;
  onOpenGuide: (id: string) => void;
  onAnswer: (message: ChatMessage, answers: Record<string, string | number>) => void;
}

export function MessageView({
  message,
  panelItineraryId,
  onOpen,
  onOpenExpenses,
  onOpenGuide,
  onAnswer,
}: Props) {
  if (message.role === "user") {
    return (
      <div className="msg user">
        <div className="bubble">{message.text}</div>
      </div>
    );
  }

  const { steps, done, artifact } = message;
  const itinerary = artifact?.itinerary;
  const stopCount = itinerary?.days.reduce((n, d) => n + d.stops.length, 0) ?? 0;

  return (
    <div className="msg assistant">
      <div className="avatar" aria-hidden>
        <MapPinned size={16} />
      </div>
      <div className="content">
        {steps.length > 0 &&
          (done ? (
            <details className="steps-done">
              <summary>
                <ChevronRight size={14} aria-hidden /> Planned in {steps.length} steps
              </summary>
              <ul>
                {steps.map((step) => (
                  <li key={step.id}>
                    <Check size={12} aria-hidden /> {step.label}
                  </li>
                ))}
              </ul>
            </details>
          ) : (
            <ul className="steps-live" aria-live="polite">
              {steps.map((step, index) => (
                <li key={step.id} className={index === steps.length - 1 ? "active" : "done"}>
                  {index === steps.length - 1 ? (
                    <Loader2 size={13} className="spin" aria-hidden />
                  ) : (
                    <Check size={13} aria-hidden />
                  )}
                  {step.label}
                </li>
              ))}
            </ul>
          ))}

        {message.text && <p className="text">{message.text}</p>}
        {!done && !message.text && steps.length === 0 && <span className="typing">…</span>}

        {message.interrupt && (
          <ClarifyForm
            key={message.interrupt.interruptId}
            form={message.interrupt}
            onSubmit={(answers) => onAnswer(message, answers)}
          />
        )}

        {message.guideCard && (
          <button
            type="button"
            className="artifact-card"
            onClick={() => onOpenGuide(message.guideCard?.id ?? "")}
          >
            <span className="art-icon">
              <BookOpen size={18} aria-hidden />
            </span>
            <span className="art-text">
              <strong>City guide · {message.guideCard.name}</strong>
              <small>Famous for, history and faith, food and shopping, events</small>
            </span>
            <ChevronRight size={16} aria-hidden />
          </button>
        )}

        {message.expenseCard && (
          <button type="button" className="artifact-card" onClick={onOpenExpenses}>
            <span className="art-icon">
              <Wallet size={18} aria-hidden />
            </span>
            <span className="art-text">
              <strong>Trip expenses · {formatInr(message.expenseCard.total)}</strong>
              <small>
                {message.expenseCard.count} {message.expenseCard.count === 1 ? "entry" : "entries"}{" "}
                · Breakdown &amp; budget
              </small>
            </span>
            <ChevronRight size={16} aria-hidden />
          </button>
        )}

        {itinerary && artifact && (
          <button
            type="button"
            className={`artifact-card ${panelItineraryId === itinerary.id ? "open" : ""}`}
            onClick={() => onOpen(artifact)}
          >
            <span className="art-icon">
              <MapPinned size={18} aria-hidden />
            </span>
            <span className="art-text">
              <strong>{itinerary.title}</strong>
              <small>
                {itinerary.days.length} {itinerary.days.length === 1 ? "day" : "days"} · {stopCount}{" "}
                stops ·{" "}
                {!artifact.extras
                  ? "Map & itinerary"
                  : artifact.extras.mode === null
                    ? "Map, options & hotels"
                    : artifact.extras.mode === "local"
                      ? "Map, costs & local plan"
                    : "Map, costs & hotels"}
              </small>
            </span>
            <ChevronRight size={16} aria-hidden />
          </button>
        )}
      </div>
    </div>
  );
}
