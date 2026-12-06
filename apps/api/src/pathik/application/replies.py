"""The assistant's wording for plan results. Everything it states comes from the plan itself."""

from pathik.domain.formatting import format_inr, hours_minutes
from pathik.domain.route_request import RouteRequest
from pathik.domain.trip import RoutePlan, TripExtras

HELP = (
    "I can plan a city break or a road, train or flight trip. Try “Explore Hyderabad for 2 days” "
    "or “Plan a trip from Raipur to Varanasi by road for 7 days”."
)


def _join(items: list[str]) -> str:
    return f"{', '.join(items[:-1])} and {items[-1]}" if len(items) > 1 else "".join(items)


def _plural(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


def options_text(req: RouteRequest, extras: TripExtras) -> str:
    lines = [
        f"Here's how {extras.route_label} compares for {_plural(req.travellers, 'traveller')} "
        "(estimates, including hotels and food for the trip):"
    ]
    for option in extras.options:
        lines.append(
            f"• {option.label}: about {hours_minutes(option.total_minutes)} travelling, "
            f"trip total {format_inr(option.total_cost_inr)}"
        )
    cheapest = min(extras.options, key=lambda o: o.total_cost_inr)
    fastest = min(extras.options, key=lambda o: o.total_minutes)
    lines.append(f"Cheapest: {cheapest.label}. Fastest: {fastest.label}.")
    stays = [
        f"{c.city}: {', '.join(h.name for h in c.hotels[:3])}"
        for c in extras.city_hotels
        if c.hotels
    ]
    if stays:
        lines.append(f"Hotels to consider: {' · '.join(stays)}.")
    lines.append(
        "Tell me how you'd like to go, for example “go by road”, “by train” or “by flight”, and "
        "I'll build the day-by-day plan with stays. Road, train and flight times and fares are "
        "estimates, so check IRCTC or airline apps before booking."
    )
    return "\n".join(lines)


def plan_text(req: RouteRequest, plan: RoutePlan, *, edited: bool) -> str:
    extras, itinerary = plan.extras, plan.itinerary
    mode_word = {
        "road": "by road",
        "train": "by train",
        "flight": "by flight",
        "local": "city plan",
    }[str(extras.mode)]
    lines = [
        f"{'Updated: ' if edited else ''}{extras.route_label} {mode_word}, {extras.days} days for "
        f"{_plural(req.travellers, 'traveller')}."
    ]
    if extras.mode == "local":
        lines.append(
            f"Local travel between stops is about {hours_minutes(extras.travel_minutes)} in total."
        )
        for day in itinerary.days:
            visits = [
                stop.name
                for stop in day.stops
                if stop.kind.value in {"sight", "temple", "food", "event", "shopping"}
            ]
            if visits:
                lines.append(f"• Day {day.day_number}: {_join(visits)}")
    elif extras.mode == "road":
        lines.append(
            f"Distance: {extras.distance_km} km, about {hours_minutes(extras.travel_minutes)} of "
            f"driving (with a traffic allowance). At {req.drive_hours_per_day:g} h a day that's "
            f"{_plural(extras.travel_days, 'day')} on the road."
        )
    else:
        lines.append(
            f"Travel: about {extras.distance_km} km of road distance. By {extras.mode} that's "
            f"roughly {hours_minutes(extras.travel_minutes)} in total (estimated)."
        )
    nights: list[str] = []
    for index, day in enumerate(itinerary.days[:-1]):
        hotel = day.stops[-1]
        if hotel.kind.value != "stay":
            continue
        visits = [s.name for s in day.stops if s.id.startswith("wiki-")]
        town = plan.night_towns[index] if index < len(plan.night_towns) else None
        stay = f"{town} ({hotel.name})" if town else hotel.name
        arrow = f"{_join(visits)} → " if visits else ""
        nights.append(f"• Day {day.day_number}: {arrow}night in {stay}")
    if nights:
        lines.append("Day by day:")
        lines.extend(nights[:8])
        if len(nights) > 8:
            lines.append(f"…and {len(nights) - 8} more nights in the panel.")
    breakdown = ", ".join(
        f"{c.label.replace(' (estimate)', '').lower()} {format_inr(c.amount_inr)}"
        for c in extras.costs
    )
    lines.append(
        f"Estimated cost: {format_inr(extras.total_inr)} ({format_inr(extras.per_person_inr)} per "
        f"person): {breakdown}."
    )
    if extras.mode == "road":
        lines.append(
            f"I assumed {req.mileage_kmpl:g} km/l and petrol at ₹{req.fuel_price_inr:g}/l. "
            "Say “mileage 18” or “petrol 105” to change it."
        )
    if plan.skipped:
        lines.append(f"I couldn't find {', '.join(plan.skipped)}, so it's left out.")
    lines.append("The itinerary passed Pathik's validation checks.")
    panel_contents = (
        "map, local routes and costs"
        if extras.mode == "local"
        else "map, hotels and cost breakdown"
    )
    lines.append(f"Open the panel on the right for the {panel_contents}. All costs are estimates.")
    return "\n".join(lines)
