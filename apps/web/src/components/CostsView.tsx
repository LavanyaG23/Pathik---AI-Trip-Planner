import { formatInr } from "../kinds";
import type { TripExtras } from "../types";

export function CostsView({ extras }: { extras: TripExtras }) {
  return (
    <div className="costs">
      <div className="exp-total">
        <span className="exp-label">
          Estimated trip cost · {extras.travellers} traveller{extras.travellers > 1 ? "s" : ""}
        </span>
        <strong>{formatInr(extras.totalInr)}</strong>
        <span className="exp-label">{formatInr(extras.perPersonInr)} per person</span>
      </div>

      <section>
        <h3>Breakdown</h3>
        <ul className="cost-lines">
          {extras.costs.map((line) => (
            <li key={line.label}>
              <span className="cost-label">
                {line.label}
                <small>{line.detail}</small>
              </span>
              <strong>{formatInr(line.amountInr)}</strong>
            </li>
          ))}
        </ul>
      </section>

      <section>
        <h3>Assumptions</h3>
        <ul className="assumptions">
          {extras.assumptions.map((a) => (
            <li key={a}>{a}</li>
          ))}
        </ul>
      </section>
    </div>
  );
}
