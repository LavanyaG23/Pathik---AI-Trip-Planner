"""Reads a trip request from text. A port of the prototype's ``route/parse.ts``.

Deterministic and dependency-free so it can be tested without any provider.
"""

import re
from typing import Literal

from pydantic import BaseModel, Field

TravelMode = Literal["road", "train", "flight"]

DEFAULT_MILEAGE_KMPL = 15.0
DEFAULT_PETROL_INR = 100.0
DEFAULT_DIESEL_INR = 90.0
DEFAULT_DRIVE_HOURS = 6.0
DEFAULT_TRAVELLERS = 2


class RouteRequest(BaseModel):
    """What the user asked for. ``mode`` is None until they choose, so all modes are compared."""

    waypoints: list[str] = Field(min_length=2, max_length=8)
    mode: TravelMode | None = None
    days: int | None = Field(default=None, ge=1, le=30)
    travellers: int = Field(default=DEFAULT_TRAVELLERS, ge=1, le=20)
    mileage_kmpl: float = Field(default=DEFAULT_MILEAGE_KMPL, ge=5, le=40)
    fuel_price_inr: float = Field(default=DEFAULT_PETROL_INR, gt=0, le=500)
    drive_hours_per_day: float = Field(default=DEFAULT_DRIVE_HOURS, ge=2, le=12)
    budget_inr: float | None = Field(default=None, gt=0)
    round_trip: bool = False
    interests: list[str] = Field(default_factory=list)
    # How many more (or fewer) sights per day than the default, from "add more places".
    extra_places: int = Field(default=0, ge=-1, le=3)


def parse_budget(text: str) -> int | None:
    """An amount like "₹5000", "5k" or "budget 12,000"; values under ₹500 are ignored."""
    patterns = (
        r"(?:₹|rs\.?\s*|inr\s*)\s*(\d[\d,]*(?:\.\d+)?)\s*(k|thousand)?",
        r"(\d+(?:\.\d+)?)\s*(k|thousand)\b",
        r"budget\D{0,15}(\d[\d,]*)\s*(k)?",
    )
    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)
        if not match:
            continue
        try:
            base = float(match.group(1).replace(",", ""))
        except ValueError:
            continue
        value = base * 1000 if match.group(2) else base
        if value >= 500:
            return round(value)
    return None


# Words that can follow a place name in a sentence but are not part of it.
_CUT = re.compile(
    r"\s+(?:by|for|in|with|including|include|also|must|using|within|under|budget|mileage|petrol"
    r"|diesel|car|people|persons|travell?ers|days?|nights?|and|then|via|so|where|which|that"
    r"|please)\b.*$|\s+\d.*$",
    re.IGNORECASE,
)
_NOT_A_PLACE = frozenset(
    "also include including must visit see explore stops stop places the a my me it there some "
    "all few good options option best back return in on at our your their".split()
)


def _title_case(text: str) -> str:
    return re.sub(r"\b\w", lambda m: m.group(0).upper(), text)


def _clean_place(raw: str) -> str | None:
    text = _CUT.sub("", re.sub(r"[?!.,]+$", "", raw).strip()).strip()
    if not text or text[0].isdigit():
        return None
    words = text.split()
    if words[0].lower() in _NOT_A_PLACE or len(words) > 3:
        return None
    return _title_case(text)


def _parse_waypoints(text: str) -> list[str]:
    match = re.search(r"\bfrom\s+(.+?)\s+to\s+(.+)$", text, re.IGNORECASE) or re.search(
        r"\b(?:trip|travel|drive|journey|route|road ?trip)\s+(?:of\s+)?(.+?)\s+to\s+(.+)$",
        text,
        re.IGNORECASE,
    )
    if not match:
        return []
    origin = _clean_place(match.group(1))
    if not origin:
        return []
    parts = re.split(
        r"\s*(?:,|\band\b|\bthen\b|\bback\s+to\b|\bto\b|\bvia\b|\bfollowed by\b)\s*",
        match.group(2),
        flags=re.IGNORECASE,
    )
    rest = [place for place in (_clean_place(part) for part in parts) if place]
    names = [origin, *rest]
    return [n for i, n in enumerate(names) if i == 0 or n.lower() != names[i - 1].lower()]


def _parse_mode(text: str) -> TravelMode | None:
    modes: set[TravelMode] = set()
    if re.search(r"\b(road|car|drive|driving|self[- ]drive|road ?trip|mileage)\b", text, re.I):
        modes.add("road")
    if re.search(r"\b(train|rail|railway|irctc)\b", text, re.I):
        modes.add("train")
    if re.search(r"\b(flight|flights|fly|flying|plane|airplane)\b", text, re.I):
        modes.add("flight")
    return next(iter(modes)) if len(modes) == 1 else None


def _parse_travellers(text: str) -> int | None:
    direct = re.search(
        r"(\d+)\s*(?:people|persons?|travell?ers|adults|pax|friends|members)\b", text, re.I
    )
    group = re.search(r"\b(?:family|group|party) of (\d+)\b", text, re.I) or re.search(
        r"\b(\d+) of us\b", text, re.I
    )
    count = int(direct.group(1)) if direct else int(group.group(1)) if group else None
    if count is not None:
        return min(max(count, 1), 20)
    if re.search(r"\bsolo\b|\bby myself\b|\balone\b", text, re.I):
        return 1
    if re.search(r"\bcouple\b", text, re.I):
        return 2
    return None


def _parse_days(text: str) -> int | None:
    numeric = re.search(r"(\d+)\s*-?\s*(?:days?|nights?)\b", text, re.I)
    if numeric:
        return min(max(int(numeric.group(1)), 1), 30)
    return 2 if re.search(r"\bweekend\b", text, re.I) else None


class RouteDefaults(BaseModel):
    """Starting values for a new request, normally the user's saved preferences."""

    travellers: int = DEFAULT_TRAVELLERS
    mileage_kmpl: float = DEFAULT_MILEAGE_KMPL
    fuel_price_inr: float = DEFAULT_PETROL_INR
    drive_hours_per_day: float = DEFAULT_DRIVE_HOURS


class RequirementsPatch(BaseModel):
    """What a language model may say about a request: values only, never facts about places."""

    waypoints: list[str] | None = None
    mode: TravelMode | None = None
    days: int | None = Field(default=None, ge=1, le=30)
    travellers: int | None = Field(default=None, ge=1, le=20)
    mileage_kmpl: float | None = Field(default=None, ge=5, le=40)
    fuel_price_inr: float | None = Field(default=None, gt=0, le=500)
    drive_hours_per_day: float | None = Field(default=None, ge=2, le=12)
    budget_inr: float | None = Field(default=None, gt=0)
    round_trip: bool | None = None


def apply_patch(
    patch: RequirementsPatch, previous: RouteRequest | None, defaults: RouteDefaults | None = None
) -> RouteRequest | None:
    """Merge a patch into the previous request, or start a new one when it names two places."""
    changes = {k: v for k, v in patch.model_dump().items() if v is not None}
    places = [p.strip().title() for p in changes.pop("waypoints", None) or [] if p.strip()]
    base = defaults or RouteDefaults()
    if len(places) >= 2:
        data: dict[str, object] = {
            "waypoints": places,
            "travellers": previous.travellers if previous else base.travellers,
            "mileage_kmpl": previous.mileage_kmpl if previous else base.mileage_kmpl,
            "fuel_price_inr": previous.fuel_price_inr if previous else base.fuel_price_inr,
            "drive_hours_per_day": previous.drive_hours_per_day
            if previous
            else base.drive_hours_per_day,
        }
        if changes.pop("round_trip", False) and places[-1].lower() != places[0].lower():
            places.append(places[0])
            data["waypoints"] = places
    elif previous is not None and changes:
        data = previous.model_dump()
    else:
        return None
    data.update({k: v for k, v in changes.items() if k != "round_trip"})
    data["round_trip"] = (
        str(data["waypoints"][-1]).lower() == str(data["waypoints"][0]).lower()  # type: ignore[index]
    )
    return RouteRequest.model_validate(data)


_THINGS = r"(?:places|sights|stops|things|attractions|spots|temples|ghats|forts)"


def _parse_pace(text: str) -> int | None:
    """+1 for "add some more places", -1 for "fewer places" or "a slower pace"."""
    if re.search(rf"\b(?:fewer|less)\s+{_THINGS}\b|\bslower pace\b|\bless packed\b", text, re.I):
        return -1
    if re.search(
        rf"\bmore\s+{_THINGS}\b|\bmore to (?:see|do|visit)\b|\bpack (?:more|it) in\b", text, re.I
    ):
        return 1
    return None


def parse_route_request(
    text: str, previous: RouteRequest | None, defaults: RouteDefaults | None = None
) -> RouteRequest | None:
    """Read "from A to B (and back to C) by road for N days ..." into a request.

    With a previous request, a message without places only updates its settings.
    """
    base = previous or defaults or RouteDefaults()
    places = _parse_waypoints(text)
    mode = _parse_mode(text)
    days = _parse_days(text)
    travellers = _parse_travellers(text)
    mileage = re.search(r"(\d+(?:\.\d+)?)\s*(?:kmpl|km\s*/\s*l|km per lit)", text, re.I) or (
        re.search(r"mileage\D{0,8}(\d+(?:\.\d+)?)", text, re.I)
    )
    fuel = re.search(r"(?:petrol|diesel|fuel)\D{0,15}(\d{2,3}(?:\.\d+)?)", text, re.I)
    diesel = bool(re.search(r"\bdiesel\b", text, re.I))
    hours = re.search(
        r"(\d+(?:\.\d+)?)\s*(?:h|hrs?|hours?)\s*(?:of\s+)?(?:driving|drive)?\s*"
        r"(?:per|a|each|/)\s*day",
        text,
        re.I,
    )
    budget = parse_budget(text)
    pace = _parse_pace(text)

    has_settings = any(
        value is not None for value in (mode, days, travellers, mileage, fuel, hours, budget, pace)
    )
    has_settings = has_settings or diesel
    is_new = len(places) >= 2
    if not is_new and not (previous and has_settings):
        return None

    if is_new:
        data: dict[str, object] = {
            "waypoints": places,
            "travellers": base.travellers,
            "mileage_kmpl": base.mileage_kmpl,
            "fuel_price_inr": base.fuel_price_inr,
            "drive_hours_per_day": base.drive_hours_per_day,
        }
    else:
        assert previous is not None
        data = previous.model_dump()

    if mode:
        data["mode"] = mode
    if days is not None:
        data["days"] = days
    if travellers is not None:
        data["travellers"] = travellers
    if mileage:
        data["mileage_kmpl"] = min(max(float(mileage.group(1)), 5), 40)
    if fuel:
        data["fuel_price_inr"] = float(fuel.group(1))
    elif diesel and not previous:
        data["fuel_price_inr"] = DEFAULT_DIESEL_INR
    if hours:
        data["drive_hours_per_day"] = min(max(float(hours.group(1)), 2), 12)
    if budget is not None:
        data["budget_inr"] = budget
    if pace is not None:
        data["extra_places"] = min(max(int(str(data.get("extra_places", 0))) + pace, -1), 3)

    if is_new:
        waypoints = list(places)
        wants_return = re.search(
            r"\b(round ?trip|return trip|come back|and back(?!\s+to)|return)\b", text, re.I
        )
        if wants_return and waypoints[-1].lower() != waypoints[0].lower():
            waypoints.append(waypoints[0])
        data["waypoints"] = waypoints
        data["round_trip"] = waypoints[-1].lower() == waypoints[0].lower()
    return RouteRequest.model_validate(data)
