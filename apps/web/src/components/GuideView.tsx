import { AlertTriangle, CalendarDays, ExternalLink, MapPin } from "lucide-react";
import { type ReactNode, useState } from "react";
import { type GuideIssue, reportGuideItem } from "../client";
import { type CityGuide, GUIDES, type GuideEvent, type GuideItem } from "../guides";

interface Props {
  /** Guide ids available for this chat, in display order. */
  cityIds: string[];
  focusId?: string | null;
}

function Refs({ refs }: { refs?: number[] }) {
  if (!refs || refs.length === 0) return null;
  return (
    <sup className="refs">
      {refs.map((n) => (
        <a key={n} href={`#guide-src-${n}`} aria-label={`Source ${n}`}>
          [{n}]
        </a>
      ))}
    </sup>
  );
}

function Items({ items }: { items: GuideItem[] }) {
  return (
    <ul className="guide-items">
      {items.map((item) => (
        <li key={item.name}>
          <strong>
            {item.name}
            <Refs refs={item.refs} />
          </strong>
          {item.area && (
            <span className="guide-area">
              <MapPin size={11} aria-hidden /> {item.area}
            </span>
          )}
          <span>{item.why}</span>
        </li>
      ))}
    </ul>
  );
}

function Events({ events }: { events: GuideEvent[] }) {
  return (
    <ul className="guide-items">
      {events.map((event) => (
        <li key={event.name}>
          <strong>
            {event.name}
            <Refs refs={event.refs} />
          </strong>
          <span className="guide-area">
            <CalendarDays size={11} aria-hidden /> {event.when}
          </span>
          <span>{event.note}</span>
        </li>
      ))}
    </ul>
  );
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="guide-section">
      <h3>{title}</h3>
      {children}
    </section>
  );
}

function GuideBody({ guide }: { guide: CityGuide }) {
  const f = guide.famous_for;
  const items = (title: string, list: GuideItem[]) =>
    list.length > 0 && (
      <Section title={title}>
        <Items items={list} />
      </Section>
    );
  return (
    <>
      <p className="guide-summary">{guide.summary}</p>

      {items("Famous for · Textiles", f.textiles)}
      {items("Famous for · Food", f.food)}
      {items("Famous for · Architecture", f.architecture)}
      {items("Famous for · Jewellery and crafts", f.jewellery_and_crafts)}
      {items("History and faith", guide.history_and_faith)}
      {items("Where to eat", guide.eat)}
      {items("Where to shop", guide.shop)}
      {guide.events.length > 0 && (
        <Section title="Festivals and events">
          <Events events={guide.events} />
        </Section>
      )}
      <Section title="Tips">
        <ul className="guide-tips">
          {guide.tips.map((tip) => (
            <li key={tip}>{tip}</li>
          ))}
        </ul>
      </Section>
      <Section title="Sources">
        <ol className="guide-sources">
          {guide.sources.map((source, index) => (
            <li key={source.url} id={`guide-src-${index + 1}`}>
              <a href={source.url} target="_blank" rel="noreferrer">
                {source.title} <ExternalLink size={11} aria-hidden />
              </a>
              {source.license && <small> · {source.license}</small>}
            </li>
          ))}
        </ol>
      </Section>
    </>
  );
}

export function GuideView({ cityIds, focusId }: Props) {
  const [picked, setPicked] = useState<string | null>(null);
  const available = cityIds.filter((id) => GUIDES[id]);
  const currentId =
    (picked && available.includes(picked) ? picked : null) ??
    (focusId && available.includes(focusId) ? focusId : null) ??
    available[0];
  const guide = currentId ? GUIDES[currentId] : null;
  if (!guide) return null;

  return (
    <div className="guide">
      {available.length > 1 && (
        <div className="tabs" role="tablist" aria-label="Cities">
          {available.map((id) => (
            <button
              key={id}
              role="tab"
              aria-selected={id === guide.id}
              className={id === guide.id ? "on" : ""}
              onClick={() => setPicked(id)}
            >
              {GUIDES[id].city}
            </button>
          ))}
        </div>
      )}
      <p className="notice">
        <AlertTriangle size={14} aria-hidden /> {reviewNotice(guide)} Event dates change every year
        and shops can change, so confirm locally.
      </p>
      <GuideBody guide={guide} />
      {guide.status && <ReportForm guide={guide} />}
    </div>
  );
}

function reviewNotice(guide: CityGuide): string {
  if (guide.review) {
    const when = guide.review.reviewedAt ? ` on ${guide.review.reviewedAt.slice(0, 10)}` : "";
    return `Reviewed${guide.review.reviewer ? ` by ${guide.review.reviewer}` : ""}${when}.`;
  }
  if (guide.status === "limited") return "A short guide that has not been reviewed by a local expert.";
  if (guide.status) {
    const left = guide.droppedItems
      ? ` ${guide.droppedItems} items without a source were left out.`
      : "";
    return `Draft guide, not yet reviewed by a local expert.${left}`;
  }
  return "Prototype guide, not reviewed by a local expert.";
}

const ISSUES: { value: GuideIssue; label: string }[] = [
  { value: "wrong", label: "Wrong" },
  { value: "closed", label: "Closed or gone" },
  { value: "outdated", label: "Out of date" },
  { value: "offensive", label: "Offensive" },
  { value: "other", label: "Something else" },
];

/** Lets a reader tell the reviewers about a mistake; reports go to the review queue. */
function ReportForm({ guide }: { guide: CityGuide }) {
  const f = guide.famous_for;
  const names = [
    ...f.textiles,
    ...f.food,
    ...f.architecture,
    ...f.jewellery_and_crafts,
    ...guide.history_and_faith,
    ...guide.eat,
    ...guide.shop,
    ...guide.events,
  ].map((item) => item.name);
  const [item, setItem] = useState(names[0] ?? "");
  const [issue, setIssue] = useState<GuideIssue>("wrong");
  const [comment, setComment] = useState("");
  const [state, setState] = useState<"idle" | "sending" | "sent" | "failed">("idle");
  if (names.length === 0) return null;

  const send = async () => {
    setState("sending");
    try {
      await reportGuideItem(guide.id, { item_name: item, issue, comment: comment.trim() || null });
      setState("sent");
      setComment("");
    } catch {
      setState("failed");
    }
  };

  return (
    <details className="guide-report">
      <summary>Report an issue with this guide</summary>
      <label>
        Item
        <select value={item} onChange={(e) => setItem(e.target.value)}>
          {names.map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
      </label>
      <label>
        What is wrong
        <select value={issue} onChange={(e) => setIssue(e.target.value as GuideIssue)}>
          {ISSUES.map((i) => (
            <option key={i.value} value={i.value}>
              {i.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Details (optional)
        <textarea
          value={comment}
          maxLength={1000}
          rows={2}
          onChange={(e) => setComment(e.target.value)}
        />
      </label>
      <button type="button" className="ghost" disabled={state === "sending"} onClick={send}>
        Send report
      </button>
      {state === "sent" && <p role="status">Thanks. A reviewer will look at it.</p>}
      {state === "failed" && <p role="alert">The report could not be sent. Try again later.</p>}
    </details>
  );
}
