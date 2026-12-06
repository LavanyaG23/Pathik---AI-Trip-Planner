import {
  AlertTriangle,
  BadgeCheck,
  BookOpen,
  Car,
  Clock,
  CloudOff,
  Download,
  ExternalLink,
  GitCompareArrows,
  Map as MapIcon,
  Printer,
  Receipt,
  ShieldAlert,
  Wallet,
  X,
} from "lucide-react";
import { type CSSProperties, useMemo, useState } from "react";
import type { ValidationResult } from "../api";
import { type PanelExport, downloadPanel, printPanel } from "../export";
import type { Expense } from "../expenses";
import { KINDS, formatDuration, formatInr } from "../kinds";
import type { Itinerary, ItineraryDay, Stop, TripExtras } from "../types";
import { CostsView } from "./CostsView";
import { ExpensesView } from "./ExpensesView";
import { GuideView } from "./GuideView";
import { HotelList } from "./HotelList";
import type { EditOperation } from "../client";
import { MapView } from "./MapView";
import { OptionsView } from "./OptionsView";

export type PanelTab = "trip" | "costs" | "options" | "guide" | "expenses";

interface Props {
  artifact: {
    id?: string;
    version?: number;
    itinerary: Itinerary;
    validation: ValidationResult | null;
    extras?: TripExtras;
  } | null;
  tab: PanelTab;
  onTab: (tab: PanelTab) => void;
  expenses: Expense[];
  budget: number | null;
  onDeleteExpense: (id: string) => void;
  onEditExpense?: (id: string, changes: { amount?: number; note?: string }) => void;
  onEdit?: (operations: EditOperation[]) => void;
  editing?: boolean;
  onAsk: (text: string) => void;
  onClose: () => void;
  guideCityIds: string[];
  guideFocusId: string | null;
}

function ValidationBadge({ result }: { result: ValidationResult | null }) {
  if (!result) return null;
  if (result.state === "valid") {
    return (
      <span className="badge ok" title={result.requestId ? `Request ${result.requestId}` : undefined}>
        <BadgeCheck size={14} aria-hidden /> Validated by Pathik API
      </span>
    );
  }
  if (result.state === "invalid") {
    return (
      <span className="badge bad" title={result.detail}>
        <ShieldAlert size={14} aria-hidden /> Rejected by API
      </span>
    );
  }
  return (
    <span className="badge muted">
      <CloudOff size={14} aria-hidden /> Not validated (API unreachable)
    </span>
  );
}

const clean = (name: string) => name.replace(/^(Leave|Start:|Arrive:)\s*/, "");

function StopRow({
  stop,
  index,
  selected,
  extras,
  onSelect,
  onEdit,
  editing,
}: {
  stop: Stop;
  index: number;
  selected: boolean;
  extras?: TripExtras;
  onSelect: (id: string) => void;
  onEdit?: (operations: EditOperation[]) => void;
  editing?: boolean;
}) {
  const { Icon, color, label } = KINDS[stop.kind];
  const note = extras?.places[stop.id];
  const hotels = stop.id.startsWith("stay-") ? extras?.hotels[stop.id] : undefined;
  // Only places to visit can be removed; stays are swapped and the route's ends are fixed.
  const removable = !!onEdit && stop.id.startsWith("wiki-");
  return (
    <div>
      <button
        id={`stop-${stop.id}`}
        type="button"
        className={`stop ${selected ? "sel" : ""}`}
        style={{ "--accent": color } as CSSProperties}
        onClick={() => onSelect(stop.id)}
      >
        <span className="num">{index + 1}</span>
        <span className="body">
          <span className="name">{stop.name}</span>
          <span className="meta">
            <Icon size={12} aria-hidden /> {label}
            {stop.opening_hours && <> · {stop.opening_hours}</>}
            {stop.optional && <> · optional</>}
          </span>
          {note && <span className="meta desc">{note.description}</span>}
          {stop.warnings?.map((w) => (
            <span key={w} className="meta warn">
              <AlertTriangle size={11} aria-hidden /> {w}
            </span>
          ))}
        </span>
        {stop.estimated_cost_inr != null && (
          <span className="cost">
            {stop.estimated_cost_inr === 0 ? "Free" : formatInr(stop.estimated_cost_inr)}
            {!stop.cost_verified && <small>est.</small>}
            {stop.kind === "stay" && <small>per night</small>}
          </span>
        )}
      </button>
      {note && (
        <a className="wiki" href={note.url} target="_blank" rel="noreferrer">
          <ExternalLink size={11} aria-hidden /> Read more
        </a>
      )}
      {removable && (
        <button
          type="button"
          className="ghost remove-stop"
          disabled={editing}
          onClick={() => onEdit?.([{ op: "remove_stop", stop_id: stop.id }])}
        >
          Remove from plan
        </button>
      )}
      {hotels && hotels.length > 1 && (
        <details className="hotel-options">
          <summary>Other hotels nearby</summary>
          <HotelList
            hotels={hotels}
            disabled={editing}
            onPick={
              onEdit
                ? (hotel) => onEdit([{ op: "swap_hotel", stop_id: stop.id, hotel_id: hotel.id }])
                : undefined
            }
          />
        </details>
      )}
    </div>
  );
}

function TripContent({
  itinerary,
  extras,
  onEdit,
  editing,
}: {
  itinerary: Itinerary;
  extras?: TripExtras;
  onEdit?: (operations: EditOperation[]) => void;
  editing?: boolean;
}) {
  const multiDay = itinerary.days.length > 1;
  const [activeDay, setActiveDay] = useState(multiDay && extras ? 0 : 1);
  const [selectedStopId, setSelectedStopId] = useState<string | null>(null);

  const visible: ItineraryDay[] =
    activeDay === 0 ? itinerary.days : itinerary.days.filter((d) => d.day_number === activeDay);
  const stopCount = itinerary.days.reduce((n, d) => n + d.stops.length, 0);
  const totalKm = useMemo(
    () => itinerary.days.flatMap((d) => d.legs).reduce((sum, leg) => sum + leg.distance_km, 0),
    [itinerary],
  );
  const estimated = useMemo(
    () =>
      itinerary.days
        .flatMap((d) => d.stops)
        .reduce((sum, s) => sum + (s.estimated_cost_inr ?? 0), 0),
    [itinerary],
  );
  const limit = itinerary.daily_driving_limit_minutes;
  const single =
    activeDay === 0 || extras?.mode === null || extras?.mode === "local" ? null : visible[0];
  const driveMinutes = single ? single.legs.reduce((sum, leg) => sum + leg.travel_minutes, 0) : 0;

  const selectStop = (id: string) => {
    setSelectedStopId(id);
    document.getElementById(`stop-${id}`)?.scrollIntoView({ behavior: "smooth", block: "nearest" });
  };

  return (
    <>
      <MapView
        days={itinerary.days}
        activeDay={activeDay}
        selectedStopId={selectedStopId}
        onSelect={selectStop}
      />

      <div className="artifact-body">
        {multiDay && (
          <div className="tabs" role="tablist" aria-label="Days">
            {extras && (
              <button
                role="tab"
                aria-selected={activeDay === 0}
                className={activeDay === 0 ? "on" : ""}
                onClick={() => {
                  setActiveDay(0);
                  setSelectedStopId(null);
                }}
              >
                Full route
              </button>
            )}
            {itinerary.days.map((d) => (
              <button
                key={d.day_number}
                role="tab"
                aria-selected={d.day_number === activeDay}
                className={d.day_number === activeDay ? "on" : ""}
                onClick={() => {
                  setActiveDay(d.day_number);
                  setSelectedStopId(null);
                }}
              >
                Day {d.day_number}
              </button>
            ))}
          </div>
        )}

        {extras && extras.mode !== null ? (
          <div className="stats four">
            <div>
              <strong>{extras.distanceKm} km</strong>
              <span>{extras.mode === "local" ? "local route" : "route distance"}</span>
            </div>
            <div>
              <strong>{formatDuration(extras.travelMinutes)}</strong>
              <span>
                {extras.mode === "local"
                  ? "local travel"
                  : extras.mode === "road"
                    ? "driving"
                    : "travelling"}
              </span>
            </div>
            <div>
              <strong>
                {extras.days} d · {extras.nights} n
              </strong>
              <span>days · nights</span>
            </div>
            <div>
              <strong>{formatInr(extras.totalInr)}</strong>
              <span>est. total</span>
            </div>
          </div>
        ) : (
          <div className="stats">
            <div>
              <strong>{stopCount}</strong>
              <span>stops</span>
            </div>
            <div>
              <strong>{totalKm.toFixed(1)} km</strong>
              <span>total travel</span>
            </div>
            <div>
              <strong>{extras ? formatInr(extras.totalInr) : formatInr(estimated)}</strong>
              <span>
                {extras
                  ? "est. by road"
                  : `est. of ${itinerary.budget_inr ? formatInr(itinerary.budget_inr) : "—"}`}
              </span>
            </div>
          </div>
        )}

        {itinerary.warnings.map((warning) => (
          <p key={warning} className="notice">
            <AlertTriangle size={14} aria-hidden /> {warning}
          </p>
        ))}

        {single && (
          <div className="drive">
            <div className="drive-label">
              <Car size={14} aria-hidden /> Travel today
              <strong>{formatDuration(driveMinutes)}</strong>
              <span>of {formatDuration(limit)} limit</span>
            </div>
            <div className="meter" aria-hidden>
              <div style={{ width: `${Math.min(100, (driveMinutes / limit) * 100)}%` }} />
            </div>
          </div>
        )}

        {visible.map((day) => {
          const legByTo = new Map(day.legs.map((leg) => [leg.to_stop_id, leg]));
          return (
            <section key={day.day_number} className="day">
              {activeDay === 0 && (
                <h3 className="day-head">
                  Day {day.day_number}
                  <small>
                    {clean(day.stops[0].name)} → {clean(day.stops[day.stops.length - 1].name)}
                  </small>
                </h3>
              )}
              <ol className="timeline">
                {day.stops.map((stop, index) => {
                  const leg = legByTo.get(stop.id);
                  return (
                    <li key={stop.id}>
                      {leg && (
                        <div className="leg">
                          <Clock size={12} aria-hidden /> {formatDuration(leg.travel_minutes)} ·{" "}
                          {leg.distance_km} km
                          {leg.source_id.startsWith("estimate:") && <> · estimated</>}
                        </div>
                      )}
                      <StopRow
                        stop={stop}
                        index={index}
                        selected={stop.id === selectedStopId}
                        extras={extras}
                        onSelect={selectStop}
                        onEdit={extras && extras.mode !== null ? onEdit : undefined}
                        editing={editing}
                      />
                    </li>
                  );
                })}
              </ol>
            </section>
          );
        })}
      </div>
    </>
  );
}

export function ArtifactPanel({
  artifact,
  tab,
  onTab,
  expenses,
  budget,
  onDeleteExpense,
  onEditExpense,
  onEdit,
  editing,
  onAsk,
  onClose,
  guideCityIds,
  guideFocusId,
}: Props) {
  const extras = artifact?.extras;
  const hasCosts = !!extras && extras.costs.length > 0;
  const hasOptions = !!extras && extras.options.length > 0;
  const available: PanelTab[] = [
    ...(artifact ? (["trip"] as const) : []),
    ...(hasCosts ? (["costs"] as const) : []),
    ...(hasOptions ? (["options"] as const) : []),
    ...(guideCityIds.length > 0 ? (["guide"] as const) : []),
    "expenses",
  ];
  const current: PanelTab = available.includes(tab) ? tab : "expenses";

  const tabs: { id: PanelTab; label: string; Icon: typeof MapIcon }[] = [
    { id: "trip", label: "Trip", Icon: MapIcon },
    { id: "costs", label: "Costs", Icon: Receipt },
    { id: "options", label: "Options", Icon: GitCompareArrows },
    { id: "guide", label: "Guide", Icon: BookOpen },
    { id: "expenses", label: "Expenses", Icon: Wallet },
  ];

  const heading =
    current === "guide"
      ? "City guide"
      : current !== "expenses" && artifact
        ? artifact.itinerary.title
        : "Trip expenses";

  const exportData: PanelExport = {
    title: artifact?.itinerary.title ?? "Trip expenses",
    itinerary: artifact?.itinerary ?? null,
    extras,
    expenses,
    budget,
    guideIds: guideCityIds,
  };

  return (
    <aside className="artifact" aria-label="Trip details">
      <header className="artifact-head">
        <div>
          <h2>{heading}</h2>
          {current === "trip" && artifact ? <ValidationBadge result={artifact.validation} /> : null}
        </div>
        <div className="head-actions">
          <button
            className="icon-btn"
            type="button"
            onClick={() => downloadPanel(exportData)}
            aria-label="Download everything in this panel"
            title="Download as a web page (HTML)"
          >
            <Download size={17} aria-hidden />
          </button>
          <button
            className="icon-btn"
            type="button"
            onClick={() => printPanel(exportData)}
            aria-label="Print or save as PDF"
            title="Print or save as PDF"
          >
            <Printer size={17} aria-hidden />
          </button>
          <button className="icon-btn" type="button" onClick={onClose} aria-label="Close panel">
            <X size={18} aria-hidden />
          </button>
        </div>
      </header>

      <div className="panel-tabs" role="tablist" aria-label="Panel">
        {tabs
          .filter((t) => available.includes(t.id))
          .map(({ id, label, Icon }) => (
            <button
              key={id}
              role="tab"
              aria-selected={current === id}
              className={current === id ? "on" : ""}
              onClick={() => onTab(id)}
            >
              <Icon size={14} aria-hidden /> {label}
              {id === "expenses" && expenses.length > 0 && (
                <span className="count">{expenses.length}</span>
              )}
            </button>
          ))}
      </div>

      {current === "trip" && artifact ? (
        <TripContent
          key={artifact.itinerary.id}
          itinerary={artifact.itinerary}
          extras={extras}
          onEdit={artifact.id ? onEdit : undefined}
          editing={editing}
        />
      ) : (
        <div className="artifact-body">
          {current === "costs" && extras && <CostsView extras={extras} />}
          {current === "options" && extras && <OptionsView extras={extras} onAsk={onAsk} />}
          {current === "guide" && <GuideView cityIds={guideCityIds} focusId={guideFocusId} />}
          {current === "expenses" && (
            <ExpensesView
              expenses={expenses}
              itinerary={artifact?.itinerary ?? null}
              budget={budget}
              onDelete={onDeleteExpense}
              onEdit={onEditExpense}
            />
          )}
        </div>
      )}
    </aside>
  );
}
