"""Which map results count as sights and hotels (rules from the prototype's ``geo.ts``)."""

import re
from collections.abc import Iterable, Mapping

from pathik.domain.geo import LatLon, haversine_km
from pathik.domain.itinerary import StopType
from pathik.domain.trip import Hotel

_REJECT = re.compile(
    r"\b(village|town|city|locality|neighbou?rhood|district|tehsil|taluk|panchayat|constituency"
    r"|block|municipality|suburb|settlement|census|railway station|airport|school|college"
    r"|institute|hospital|bank|company|stadium|cricket|film|politician|album|highway|road)\b",
    re.IGNORECASE,
)
_TEMPLE = re.compile(
    r"\b(temple|mandir|shrine|ashram|jyotirlinga|shakti ?peeth|pilgrimage|tirtha?)\b",
    re.IGNORECASE,
)
_HINDU_SITE = re.compile(
    r"\b(hindu(?:ism)?|mandir|jyotirlinga|shakti ?peeth|char ?dham|dhaa?m|tirtha?|"
    r"vaishnav(?:ism)?|shaiv(?:ism)?|shakt(?:ism)?|shiva|shiv|vishnu|krishna|"
    r"rama|ram|hanuman|durga|kali|lakshmi|ganesh|ganesha|jagannath|"
    r"venkateswara|balaji|ayyappa|murugan|parvati|saraswati)\b",
    re.IGNORECASE,
)
_OTHER_FAITH = re.compile(
    r"\b(buddhist|buddhism|buddha|sikh|sikhism|jain|jainism|christian|christianity|"
    r"church|cathedral|mosque|masjid|islam|muslim|dargah|synagogue|jewish|judaism|"
    r"monastery|stupa|gurdwara)\b",
    re.IGNORECASE,
)
_RELIGIOUS_SITE = re.compile(
    r"\b(temple|shrine|place of worship|monastery|stupa|gurdwara|dargah|mosque|masjid|"
    r"church|cathedral|synagogue|ashram|mandir)\b",
    re.IGNORECASE,
)
_SIGHT = re.compile(
    r"\b(fort|fortress|palace|museum|monument|tomb|ghat|waterfall|falls|lake|national park"
    r"|sanctuary|wildlife|dam|cave|caves|garden|memorial|observatory|ruins|haveli|tower|gate"
    r"|hill|viewpoint|archaeological|reservoir|zoo|stepwell|baoli|heritage|cenotaph"
    r"|temple complex)\b",
    re.IGNORECASE,
)
_STRONG = re.compile(
    r"\b(fort|palace|museum|waterfall|national park|jyotirlinga|unesco|ghat|stepwell|tomb"
    r"|sanctuary|caves)\b",
    re.IGNORECASE,
)
_NOT_A_SIGHT = re.compile(
    r"\b(hotel|resort|restaurant|mall|lodge|station|airport|junction)\b", re.I
)


def classify_place(title: str, description: str) -> tuple[StopType, int] | None:
    """Rank Wikipedia sights, allowing religious stops only when identified as Hindu."""
    text = f"{title} {description}"
    if _NOT_A_SIGHT.search(text):
        return None
    if _OTHER_FAITH.search(text) and _RELIGIOUS_SITE.search(text):
        return None
    temple = bool(_TEMPLE.search(text) and _HINDU_SITE.search(text))
    if _REJECT.search(description) and not temple and not _STRONG.search(text):
        return None
    sight = bool(_SIGHT.search(text))
    if not temple and not sight:
        return None
    score = 3 + (2 if _STRONG.search(text) else 0) + (1 if description else 0)
    if temple and not _SIGHT.search(description):
        return StopType.TEMPLE, score
    return (StopType.SIGHT if sight else StopType.TEMPLE), score


HOTEL_TYPES = frozenset({"hotel", "guest_house", "motel", "resort"})
# Hostels, government guest houses, student dorms and the like are not what travellers want.
_NOT_A_HOTEL = re.compile(
    r"\b(government|govt|boys|girls|students?|hostel|dormitory|school|college|university"
    r"|ashram|trust|bhawan|sadan)\b",
    re.IGNORECASE,
)
_CHAIN = re.compile(
    r"\b(hilton|taj|marriott|hyatt|radisson|itc|oberoi|leela|ihg|holiday inn|novotel|sheraton"
    r"|westin|vivanta|lemon tree|ramada|courtyard|fairfield|hampton|ibis|crowne)\b",
    re.IGNORECASE,
)
STAR_PRICE = {1: 1200, 2: 1500, 3: 2600, 4: 4800, 5: 8500}
DEFAULT_HOTEL_PRICE = 2000
TARGET_PRICE = 2500


def hotels_from_items(items: Iterable[Mapping[str, object]], center: LatLon) -> list[Hotel]:
    """Turn Nominatim results into up to four suggestions, mid-range options first."""
    seen: set[str] = set()
    hotels: list[Hotel] = []
    for item in items:
        raw_name = item.get("name")
        kind = item.get("type")
        name = re.sub(r"[,;.\s]+$", "", raw_name.strip()) if isinstance(raw_name, str) else ""
        if not name or not isinstance(kind, str) or kind not in HOTEL_TYPES:
            continue
        if _NOT_A_HOTEL.search(name) or name.lower() in seen:
            continue
        seen.add(name.lower())
        extratags = item.get("extratags")
        tagged = _stars(extratags.get("stars") if isinstance(extratags, dict) else None)
        stars = tagged or (4 if _CHAIN.search(name) else None)
        hotels.append(
            Hotel(
                id=f"nominatim:{item['osm_type']}{item['osm_id']}",
                name=name,
                lat=float(str(item["lat"])),
                lon=float(str(item["lon"])),
                stars=stars,
                est_price_inr=STAR_PRICE[stars] if stars else DEFAULT_HOTEL_PRICE,
            )
        )
    hotels.sort(
        key=lambda h: (
            abs(h.est_price_inr - TARGET_PRICE),
            haversine_km(center, LatLon(h.lat, h.lon)),
        )
    )
    return hotels[:4]


def _stars(value: object) -> int | None:
    try:
        stars = int(str(value).strip().split(".")[0])
    except ValueError:
        return None
    return stars if 1 <= stars <= 5 else None
