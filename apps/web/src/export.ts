import { CATEGORY_META, type Expense, type ExpenseCategory, summarize } from "./expenses";
import { type CityGuide, GUIDES } from "./guides";
import { KINDS, formatDuration, formatInr } from "./kinds";
import type { Itinerary, Stop, TripExtras } from "./types";

export interface PanelExport {
  title: string;
  itinerary: Itinerary | null;
  extras?: TripExtras;
  expenses: Expense[];
  budget: number | null;
  guideIds: string[];
}

const esc = (value: unknown) =>
  String(value ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");

const cleanName = (name: string) => name.replace(/^(Leave|Start:|Arrive:)\s*/, "");

function stopHtml(
  stop: Stop,
  index: number,
  extras: TripExtras | undefined,
  legMinutes?: number,
  legKm?: number,
) {
  const meta = KINDS[stop.kind];
  const note = extras?.places[stop.id];
  const cost =
    stop.estimated_cost_inr == null
      ? ""
      : `<span class="cost">${stop.estimated_cost_inr === 0 ? "Free" : formatInr(stop.estimated_cost_inr)}${stop.kind === "stay" ? " per night" : ""} (est.)</span>`;
  const warnings = (stop.warnings ?? []).map((w) => `<div class="warn">${esc(w)}</div>`).join("");
  const alternatives =
    stop.id.startsWith("stay-") && extras?.hotels[stop.id]?.length
      ? `<div class="sub">Other hotels nearby: ${extras.hotels[stop.id]
          .slice(1)
          .map((h) => `${esc(h.name)} (~${formatInr(h.estPriceInr)})`)
          .join(", ")}</div>`
      : "";
  return `<li>${
    legMinutes !== undefined
      ? `<div class="leg">${formatDuration(legMinutes)} · ${legKm} km</div>`
      : ""
  }<div class="stop"><span class="num">${index + 1}</span><strong>${esc(cleanName(stop.name))}</strong> <span class="kind">${meta.label}</span>${cost}
  ${note ? `<div class="sub">${esc(note.description)} · <a href="${esc(note.url)}">Wikipedia</a></div>` : ""}${warnings}${alternatives}</div></li>`;
}

function itineraryHtml(itinerary: Itinerary, extras?: TripExtras): string {
  return itinerary.days
    .map((day) => {
      const legTo = new Map(day.legs.map((l) => [l.to_stop_id, l]));
      const items = day.stops
        .map((s, i) => {
          const leg = legTo.get(s.id);
          return stopHtml(s, i, extras, leg?.travel_minutes, leg?.distance_km);
        })
        .join("");
      const first = cleanName(day.stops[0]?.name ?? "");
      const last = cleanName(day.stops[day.stops.length - 1]?.name ?? "");
      return `<section class="day" data-day="${day.day_number}"><h3 class="day-head">Day ${day.day_number} <small>${esc(first)} → ${esc(last)}</small></h3><ol>${items}</ol></section>`;
    })
    .join("");
}

/** Per-day travel time against the daily limit, shown when that day's tab is open. */
function driveHtml(itinerary: Itinerary): string {
  const limit = itinerary.daily_driving_limit_minutes;
  return itinerary.days
    .map((day) => {
      const minutes = day.legs.reduce((sum, leg) => sum + leg.travel_minutes, 0);
      const pct = Math.min(100, (minutes / limit) * 100);
      return `<div class="drive" data-day="${day.day_number}">Travel today <strong>${formatDuration(minutes)}</strong> of ${formatDuration(limit)} limit<div class="meter"><div style="width:${pct.toFixed(0)}%"></div></div></div>`;
    })
    .join("");
}

/** Runs inside the saved file: section tabs and day tabs. No map, so nothing is fetched. */
const PAGE_SCRIPT = `
(function () {
  var cfg = JSON.parse(document.getElementById("page-config").textContent);
  function all(sel) { return Array.prototype.slice.call(document.querySelectorAll(sel)); }

  function setDay(n) {
    all("[data-daytab]").forEach(function (b) {
      var on = Number(b.getAttribute("data-daytab")) === n;
      b.classList.toggle("on", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    all(".day").forEach(function (el) {
      el.classList.toggle("hide", n !== 0 && Number(el.getAttribute("data-day")) !== n);
    });
    all(".drive").forEach(function (el) {
      el.classList.toggle("hide", Number(el.getAttribute("data-day")) !== n);
    });
    var trip = document.getElementById("pane-trip");
    if (trip) trip.classList.toggle("full", n === 0);
  }

  function setTab(t) {
    all("[data-tab]").forEach(function (b) {
      var on = b.getAttribute("data-tab") === t;
      b.classList.toggle("on", on);
      b.setAttribute("aria-selected", on ? "true" : "false");
    });
    all(".pane").forEach(function (el) { el.classList.toggle("on", el.id === "pane-" + t); });
  }

  all("[data-daytab]").forEach(function (b) {
    b.addEventListener("click", function () { setDay(Number(b.getAttribute("data-daytab"))); });
  });
  all("[data-tab]").forEach(function (b) {
    b.addEventListener("click", function () { setTab(b.getAttribute("data-tab")); });
  });
  setTab(cfg.tab);
  setDay(cfg.day);
})();
`;

function table(head: string[], rows: string[][]): string {
  return `<table><thead><tr>${head.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead><tbody>${rows
    .map((r) => `<tr>${r.map((c) => `<td>${c}</td>`).join("")}</tr>`)
    .join("")}</tbody></table>`;
}

function costsHtml(extras: TripExtras): string {
  if (extras.costs.length === 0) return "";
  return `<h2>Costs</h2>${table(
    ["Item", "Amount", "How it was worked out"],
    [
      ...extras.costs.map((c) => [esc(c.label), formatInr(c.amountInr), esc(c.detail)]),
      [`<strong>Total</strong>`, `<strong>${formatInr(extras.totalInr)}</strong>`, `${formatInr(extras.perPersonInr)} per person`],
    ],
  )}<h3>Assumptions</h3><ul>${extras.assumptions.map((a) => `<li>${esc(a)}</li>`).join("")}</ul>`;
}

function optionsHtml(extras: TripExtras): string {
  if (extras.options.length === 0) return "";
  const hotels = extras.cityHotels
    .filter((c) => c.hotels.length > 0)
    .map(
      (c) =>
        `<li><strong>${esc(c.city)}:</strong> ${c.hotels
          .map((h) => `${esc(h.name)} (~${formatInr(h.estPriceInr)})`)
          .join(", ")}</li>`,
    )
    .join("");
  return `<h2>Travel options</h2>${table(
    ["Option", "Travel time", "Trip total", "Note"],
    extras.options.map((o) => [
      esc(o.label),
      formatDuration(o.totalMinutes),
      formatInr(o.totalCostInr),
      esc(o.note),
    ]),
  )}${hotels ? `<h3>Hotels to consider</h3><ul>${hotels}</ul>` : ""}`;
}

function expensesHtml(expenses: Expense[], budget: number | null): string {
  if (expenses.length === 0) return "";
  const summary = summarize(expenses);
  const categories = (Object.entries(summary.byCategory) as [ExpenseCategory, number][])
    .sort((a, b) => b[1] - a[1])
    .map(([c, v]) => `${CATEGORY_META[c].label} ${formatInr(v)}`)
    .join(" · ");
  const budgetLine =
    budget === null
      ? ""
      : summary.total > budget
        ? ` (${formatInr(summary.total - budget)} over the ${formatInr(budget)} budget)`
        : ` (${formatInr(budget - summary.total)} left of ${formatInr(budget)})`;
  return `<h2>Expenses</h2><p><strong>Spent so far: ${formatInr(summary.total)}</strong>${budgetLine}<br>${esc(categories)}</p>${table(
    ["Date", "Note", "Category", "Day", "Amount"],
    expenses.map((e) => [
      esc(new Date(e.createdAt).toLocaleDateString([], { day: "numeric", month: "short" })),
      esc(e.note),
      CATEGORY_META[e.category].label,
      e.day === null ? "" : String(e.day),
      formatInr(e.amount),
    ]),
  )}`;
}

function guideHtml(guide: CityGuide): string {
  const refs = (list?: number[]) =>
    list && list.length > 0 ? ` <sup>[${list.join(", ")}]</sup>` : "";
  const items = (title: string, list: { name: string; why: string; area?: string; refs?: number[] }[]) =>
    list.length === 0
      ? ""
      : `<h4>${esc(title)}</h4><ul>${list
          .map(
            (i) =>
              `<li><strong>${esc(i.name)}</strong>${refs(i.refs)}${i.area ? ` (${esc(i.area)})` : ""}: ${esc(i.why)}</li>`,
          )
          .join("")}</ul>`;
  const f = guide.famous_for;
  return `<section class="guide"><h2>City guide: ${esc(guide.city)}</h2>
  <p class="note">${guide.status ? "Draft guide, not yet reviewed by a local expert." : "Prototype guide, not reviewed by a local expert."} Event dates change every year and shops can change, so confirm locally.</p>
  <p>${esc(guide.summary)}</p>
  ${items("Textiles", f.textiles)}${items("Food", f.food)}${items("Architecture", f.architecture)}${items("Jewellery and crafts", f.jewellery_and_crafts)}${items("History and faith", guide.history_and_faith)}${items("Where to eat", guide.eat)}${items("Where to shop", guide.shop)}
  ${
    guide.events.length > 0
      ? `<h4>Festivals and events</h4><ul>${guide.events
          .map((e) => `<li><strong>${esc(e.name)}</strong>${refs(e.refs)} (${esc(e.when)}): ${esc(e.note)}</li>`)
          .join("")}</ul>`
      : ""
  }
  ${guide.tips.length > 0 ? `<h4>Tips</h4><ul>${guide.tips.map((t) => `<li>${esc(t)}</li>`).join("")}</ul>` : ""}
  <h4>Sources</h4><ol>${guide.sources.map((s) => `<li><a href="${esc(s.url)}">${esc(s.title)}</a></li>`).join("")}</ol></section>`;
}

const STYLE = `
  body{font:14px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;color:#1b2235;max-width:820px;margin:32px auto;padding:0 20px}
  h1{font-size:26px;margin:0 0 4px} h2{font-size:19px;margin:28px 0 8px;border-bottom:1px solid #dde2ee;padding-bottom:4px}
  h3{font-size:15px;margin:18px 0 6px} h4{font-size:13px;margin:14px 0 4px;color:#4a5570}
  .meta{color:#5b6684;font-size:12px} .stats{display:flex;gap:10px;flex-wrap:wrap;margin:14px 0}
  .stats div{border:1px solid #dde2ee;border-radius:10px;padding:8px 14px} .stats strong{display:block;font-size:17px}
  .warning{background:#fff7e6;border:1px solid #f0d28a;border-radius:8px;padding:6px 10px;margin:6px 0;font-size:12.5px}
  ol{padding-left:20px} .day li{margin:0 0 6px} .leg{color:#6a7590;font-size:12px;margin:4px 0 2px}
  .kind{color:#6a7590;font-size:12px;margin-left:6px} .cost{float:right;font-weight:600}
  .sub{color:#4a5570;font-size:12.5px} .warn{color:#a15c00;font-size:12.5px}
  table{width:100%;border-collapse:collapse;margin:8px 0;font-size:13px}
  th,td{border-bottom:1px solid #e6e9f2;padding:6px 8px;text-align:left;vertical-align:top} th{background:#f4f6fb}
  .note{background:#fff7e6;border:1px solid #f0d28a;border-radius:8px;padding:6px 10px;font-size:12.5px}
  footer{margin-top:32px;color:#6a7590;font-size:12px} a{color:#1a56c4}
  .guide,.day{break-inside:avoid-page}
  .tabbar,.daytabs{display:flex;gap:6px;flex-wrap:wrap;margin:14px 0}
  .tabbar{border-bottom:1px solid #dde2ee;padding-bottom:10px}
  .tabbar button,.daytabs button{font:inherit;padding:6px 14px;border-radius:10px;border:1px solid #dde2ee;background:#fff;color:#4a5570;cursor:pointer}
  .tabbar button.on,.daytabs button.on{background:#e07a1f;border-color:#e07a1f;color:#fff;font-weight:600}
  .pane{display:none} .pane.on{display:block} .hide{display:none!important}
  .day-head{display:none} .full .day-head{display:block} .day-head small{font-weight:400;color:#6a7590;margin-left:6px}
  .stop{padding:6px 8px}
  .num{display:inline-block;min-width:20px;height:20px;line-height:20px;margin-right:8px;border-radius:50%;background:#1d2a44;color:#fff;font-size:11px;font-weight:700;text-align:center}
  .drive{font-size:12.5px;color:#4a5570;margin:8px 0} .meter{height:6px;background:#e6e9f2;border-radius:4px;margin-top:4px}
  .meter div{height:100%;background:#e07a1f;border-radius:4px}
  @media print{body{margin:0;max-width:none} .tabbar,.daytabs,.drive{display:none!important}
    .pane,.day,.day-head{display:block!important}}
`;

const PANE_LABELS = {
  trip: "Trip",
  costs: "Costs",
  options: "Options",
  guide: "Guide",
  expenses: "Expenses",
} as const;

/** One self-contained HTML document that behaves like the side panel: section tabs and day tabs, with no map. */
export function buildPanelDocument(data: PanelExport): string {
  const { itinerary, extras } = data;
  const multiDay = !!itinerary && itinerary.days.length > 1;
  const stats =
    extras && extras.mode !== null
      ? `<div class="stats"><div><strong>${extras.distanceKm} km</strong>${extras.mode === "local" ? "local route" : "route distance"}</div><div><strong>${formatDuration(extras.travelMinutes)}</strong>${extras.mode === "local" ? "local travel" : extras.mode === "road" ? "driving" : "travelling"}</div><div><strong>${extras.days} days · ${extras.nights} nights</strong>${extras.travellers} traveller${extras.travellers > 1 ? "s" : ""}</div><div><strong>${formatInr(extras.totalInr)}</strong>estimated total</div></div>`
      : "";
  const warnings = (itinerary?.warnings ?? [])
    .map((w) => `<div class="warning">${esc(w)}</div>`)
    .join("");
  const guides = data.guideIds
    .map((id) => GUIDES[id])
    .filter((g): g is CityGuide => !!g)
    .map(guideHtml)
    .join("");
  const costs = extras ? costsHtml(extras) : "";
  const options = extras ? optionsHtml(extras) : "";
  const expenses = expensesHtml(data.expenses, data.budget);

  // Same default as the app: the whole route first for a priced multi-day trip.
  const startDay = multiDay && extras ? 0 : (itinerary?.days[0]?.day_number ?? 1);
  const dayTabs = multiDay
    ? `<div class="daytabs" role="tablist" aria-label="Days">${
        extras ? `<button role="tab" data-daytab="0">Full route</button>` : ""
      }${itinerary.days
        .map((d) => `<button role="tab" data-daytab="${d.day_number}">Day ${d.day_number}</button>`)
        .join("")}</div>`
    : "";
  const panes: { id: keyof typeof PANE_LABELS; html: string }[] = [
    ...(itinerary
      ? [
          {
            id: "trip" as const,
            html: `${stats}${warnings}${dayTabs}${driveHtml(itinerary)}<h2>Itinerary</h2>${itineraryHtml(itinerary, extras)}`,
          },
        ]
      : []),
    ...(costs ? [{ id: "costs" as const, html: costs }] : []),
    ...(options ? [{ id: "options" as const, html: options }] : []),
    ...(guides ? [{ id: "guide" as const, html: guides }] : []),
    { id: "expenses" as const, html: expenses || `<h2>Expenses</h2><p class="meta">No expenses logged yet.</p>` },
  ];
  const tab = panes[0].id;
  const tabBar =
    panes.length > 1
      ? `<div class="tabbar" role="tablist" aria-label="Sections">${panes
          .map((p) => `<button role="tab" data-tab="${p.id}">${PANE_LABELS[p.id]}</button>`)
          .join("")}</div>`
      : "";
  const config = JSON.stringify({ tab, day: startDay });
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>${esc(data.title)}</title><style>${STYLE}</style></head><body>
  <h1>${esc(data.title)}</h1><div class="meta">Planned with Pathik · ${esc(new Date().toLocaleString())}</div>
  ${tabBar}${panes.map((p) => `<section class="pane" id="pane-${p.id}">${p.html}</section>`).join("")}
  <footer>Distances come from OpenStreetMap routing. Costs, fares and hotel prices are estimates, not quotes; opening hours were not checked. Check IRCTC, airline apps and hotels before booking.</footer>
  <script type="application/json" id="page-config">${config}</script>
  <script>${PAGE_SCRIPT}</script>
  </body></html>`;
}

const fileName = (title: string) =>
  `${title
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60) || "pathik-trip"}.html`;

export function downloadPanel(data: PanelExport): void {
  const blob = new Blob([buildPanelDocument(data)], { type: "text/html;charset=utf-8" });
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = fileName(data.title);
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/** Opens the document in a new tab and starts the browser's print dialog ("Save as PDF"). */
export function printPanel(data: PanelExport): void {
  const w = window.open("", "_blank");
  if (!w) return;
  w.document.open();
  w.document.write(buildPanelDocument(data));
  w.document.close();
  w.focus();
  w.setTimeout(() => w.print(), 300);
}

