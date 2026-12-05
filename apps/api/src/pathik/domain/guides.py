"""City guides. Served from a reviewed knowledge base; until review exists, labelled drafts.

Every item must cite a source from its guide. The validator drops anything unsourced, so nothing
reaches a user as fact without a citation.
"""

import json
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field


class Citation(BaseModel):
    id: str
    title: str
    url: str
    publisher: str | None = None
    license: str | None = None
    retrieved_at: str | None = None


class GuideItem(BaseModel):
    name: str
    why: str
    area: str | None = None
    citations: list[str] = Field(default_factory=list)


class GuideEvent(BaseModel):
    name: str
    when: str
    note: str
    citations: list[str] = Field(default_factory=list)


class Review(BaseModel):
    reviewed: bool = False
    reviewer: str | None = None
    reviewed_at: str | None = None


class FamousFor(BaseModel):
    textiles: list[GuideItem] = Field(default_factory=list)
    food: list[GuideItem] = Field(default_factory=list)
    architecture: list[GuideItem] = Field(default_factory=list)
    jewellery_and_crafts: list[GuideItem] = Field(default_factory=list)


class CityGuide(BaseModel):
    id: str
    city: str
    aliases: list[str]
    summary: str
    # "draft": prototype content. "limited": published without a reviewer. "ready": reviewed.
    status: str = "draft"
    review: Review = Field(default_factory=Review)
    generated_at: str | None = None
    famous_for: FamousFor
    history_and_faith: list[GuideItem] = Field(default_factory=list)
    eat: list[GuideItem] = Field(default_factory=list)
    shop: list[GuideItem] = Field(default_factory=list)
    events: list[GuideEvent] = Field(default_factory=list)
    tips: list[str] = Field(default_factory=list)
    citations: list[Citation]
    dropped_items: int = 0


def _sourced[Item: (GuideItem, GuideEvent)](items: list[Item], known: set[str]) -> list[Item]:
    return [i for i in items if i.citations and set(i.citations) <= known]


def validate_guide(guide: CityGuide) -> CityGuide:
    """Drop every item without a valid citation, and say how many were dropped."""
    known = {c.id for c in guide.citations}
    before = _count(guide)
    cleaned = guide.model_copy(
        update={
            "famous_for": FamousFor(
                textiles=_sourced(guide.famous_for.textiles, known),
                food=_sourced(guide.famous_for.food, known),
                architecture=_sourced(guide.famous_for.architecture, known),
                jewellery_and_crafts=_sourced(guide.famous_for.jewellery_and_crafts, known),
            ),
            "history_and_faith": _sourced(guide.history_and_faith, known),
            "eat": _sourced(guide.eat, known),
            "shop": _sourced(guide.shop, known),
            "events": _sourced(guide.events, known),
        }
    )
    return cleaned.model_copy(update={"dropped_items": before - _count(cleaned)})


def _count(guide: CityGuide) -> int:
    f = guide.famous_for
    return sum(
        len(group)
        for group in (
            f.textiles,
            f.food,
            f.architecture,
            f.jewellery_and_crafts,
            guide.history_and_faith,
            guide.eat,
            guide.shop,
            guide.events,
        )
    )


_RESOURCES = Path(__file__).resolve().parents[1] / "resources"
_RESOURCE = _RESOURCES / "guides.json"
# Guides that went through the pipeline (see ``pathik.guide_pipeline``). They replace a prototype
# guide for the same city. Override with GUIDES_PUBLISHED_DIR to serve a different folder.
PUBLISHED_DIR = _RESOURCES / "guides" / "published"


def published_dir() -> Path:
    override = os.environ.get("GUIDES_PUBLISHED_DIR")
    return Path(override) if override else PUBLISHED_DIR


def load_guides(published: Path | None = None) -> dict[str, CityGuide]:
    """The prototype guides, replaced by any published ones. Every guide passes the validator."""
    raw: list[dict[str, Any]] = json.loads(_RESOURCE.read_text(encoding="utf-8"))
    folder = published if published is not None else published_dir()
    if folder.is_dir():
        raw += [
            json.loads(path.read_text(encoding="utf-8")) for path in sorted(folder.glob("*.json"))
        ]
    guides = (validate_guide(CityGuide.model_validate(item)) for item in raw)
    return {guide.id: guide for guide in guides}


@lru_cache
def all_guides() -> dict[str, CityGuide]:
    return load_guides()


def find_guide(name: str) -> CityGuide | None:
    """A guide for a place name such as "Banaras" or "Jaipur"."""
    needle = name.strip().lower()
    if not needle:
        return None
    for guide in all_guides().values():
        if any(needle == alias or alias in needle for alias in guide.aliases):
            return guide
    return None


def guides_in_text(text: str) -> list[CityGuide]:
    lower = text.lower()
    return [
        g
        for g in all_guides().values()
        if any(re.search(rf"\b{re.escape(alias)}\b", lower) for alias in g.aliases)
    ]


def review_notice(guide: CityGuide) -> str:
    """One honest sentence about who has checked this guide."""
    if guide.review.reviewed:
        who = f" by {guide.review.reviewer}" if guide.review.reviewer else ""
        when = f" on {guide.review.reviewed_at[:10]}" if guide.review.reviewed_at else ""
        return f"Reviewed{who}{when}."
    if guide.status == "limited":
        return "A short guide that has not been reviewed by a local expert."
    return "A draft that has not been reviewed by a local expert."


def guide_summary_text(guide: CityGuide) -> str:
    def names(items: list[GuideItem] | list[GuideEvent], count: int) -> str:
        return ", ".join(item.name for item in items[:count])

    f = guide.famous_for
    sections: list[tuple[str, list[Any], int]] = [
        ("Textiles", f.textiles, 2),
        ("Food", f.food, 3),
        ("Architecture", f.architecture, 3),
        ("Jewellery and crafts", f.jewellery_and_crafts, 3),
        ("Where to eat", guide.eat, 3),
        ("Where to shop", guide.shop, 3),
        ("Festivals and events", guide.events, 3),
    ]
    lines = [f"• {label}: {names(items, count)}" for label, items, count in sections if items]
    omitted = (
        f" {guide.dropped_items} items without a source were left out."
        if guide.dropped_items
        else ""
    )
    return "\n".join(
        [
            guide.summary,
            *lines,
            f"{review_notice(guide)} Event dates change every year and shops can change, so "
            f"confirm locally.{omitted} Open the Guide tab for history, faith and sources.",
        ]
    )
