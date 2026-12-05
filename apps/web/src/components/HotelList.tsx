import { formatInr } from "../kinds";
import type { Hotel } from "../types";

interface Props {
  hotels: Hotel[];
  /** When given, each alternative gets a button that makes it the chosen stay. */
  onPick?: (hotel: Hotel) => void;
  disabled?: boolean;
}

export function HotelList({ hotels, onPick, disabled }: Props) {
  if (hotels.length === 0) return null;
  return (
    <ul className="hotels">
      {hotels.map((hotel, index) => (
        <li key={hotel.id}>
          <span className="hotel-name">
            {hotel.name}
            {index === 0 && <em className="tag">picked</em>}
          </span>
          <span className="hotel-meta">
            {hotel.stars ? `${"★".repeat(hotel.stars)} · ` : ""}~{formatInr(hotel.estPriceInr)}/room
            {hotel.priceIsGuess ? " (guess)" : ""}
          </span>
          {onPick && index > 0 && (
            <button type="button" className="ghost" disabled={disabled} onClick={() => onPick(hotel)}>
              Use this hotel
            </button>
          )}
        </li>
      ))}
    </ul>
  );
}
