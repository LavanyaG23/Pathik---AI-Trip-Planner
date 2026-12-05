import { Car, Plane, TrainFront } from "lucide-react";
import { formatDuration, formatInr } from "../kinds";
import type { ModeOption, TravelMode, TripExtras } from "../types";
import { HotelList } from "./HotelList";

const ICONS: Record<TravelMode, typeof Car> = { road: Car, train: TrainFront, flight: Plane };

interface Props {
  extras: TripExtras;
  onAsk: (text: string) => void;
}

function OptionCard({
  option,
  tags,
  chosen,
  onAsk,
}: {
  option: ModeOption;
  tags: string[];
  chosen: boolean;
  onAsk: (text: string) => void;
}) {
  const Icon = ICONS[option.mode];
  return (
    <li className={`option ${chosen ? "chosen" : ""}`}>
      <div className="option-head">
        <span className="option-title">
          <Icon size={16} aria-hidden /> {option.label}
        </span>
        {tags.map((tag) => (
          <em key={tag} className="tag">
            {tag}
          </em>
        ))}
      </div>
      <div className="option-nums">
        <div>
          <strong>{formatDuration(option.totalMinutes)}</strong>
          <span>travelling</span>
        </div>
        <div>
          <strong>{formatInr(option.totalCostInr)}</strong>
          <span>trip total</span>
        </div>
      </div>
      <details>
        <summary>Leg by leg</summary>
        <ul className="legs-table">
          {option.legs.map((leg) => (
            <li key={`${leg.from}-${leg.to}`}>
              <span>
                {leg.from} → {leg.to}
              </span>
              <span>
                {leg.distanceKm} km · {formatDuration(leg.minutes)} · {formatInr(leg.costInr)}
              </span>
            </li>
          ))}
        </ul>
      </details>
      <p className="option-note">{option.note}</p>
      <button
        type="button"
        className="ghost"
        disabled={chosen}
        onClick={() => onAsk(`go by ${option.mode}`)}
      >
        {chosen ? "Planned" : `Plan by ${option.mode}`}
      </button>
    </li>
  );
}

export function OptionsView({ extras, onAsk }: Props) {
  const options = extras.options;
  const cheapest = [...options].sort((a, b) => a.totalCostInr - b.totalCostInr)[0];
  const fastest = [...options].sort((a, b) => a.totalMinutes - b.totalMinutes)[0];

  return (
    <div className="options">
      <p className="hint">
        {extras.routeLabel}. Compare ways to travel, then pick one to get the day-by-day plan.
        Totals include hotels, food and local travel. All figures are estimates.
      </p>
      <ul className="option-list">
        {options.map((option) => (
          <OptionCard
            key={option.id}
            option={option}
            tags={[
              ...(option.id === cheapest.id ? ["Cheapest"] : []),
              ...(option.id === fastest.id ? ["Fastest"] : []),
            ]}
            chosen={
              extras.mode !== null && options.find((o) => o.mode === extras.mode)?.id === option.id
            }
            onAsk={onAsk}
          />
        ))}
      </ul>

      {extras.cityHotels.some((c) => c.hotels.length > 0) && (
        <section>
          <h3>Hotels at each stop</h3>
          {extras.cityHotels.map((city) =>
            city.hotels.length > 0 ? (
              <div key={city.city} className="city-hotels">
                <h4>{city.city}</h4>
                <HotelList hotels={city.hotels} />
              </div>
            ) : null,
          )}
        </section>
      )}
    </div>
  );
}
