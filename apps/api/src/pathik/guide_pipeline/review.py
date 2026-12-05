"""Human review: each claim is shown next to the source text it rests on, and a person judges it.

The reviewer's decision is tied to the exact wording they saw. If the draft is edited afterwards,
the decision lapses and the claim must be looked at again.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from pathik.domain.guides import CityGuide, FamousFor, GuideEvent, GuideItem
from pathik.guide_pipeline.checks import normalise
from pathik.guide_pipeline.passages import Passage, digest
from pathik.guide_pipeline.workspace import Decision, ReviewState

Status = Literal["pending", "approved", "rejected"]
EXCERPT_CHARS = 360

ITEM_SECTIONS = (
    "textiles",
    "food",
    "architecture",
    "jewellery_and_crafts",
    "history_and_faith",
    "eat",
    "shop",
)


@dataclass(frozen=True)
class Evidence:
    passage_id: str
    heading: str
    source_url: str
    excerpt: str


@dataclass(frozen=True)
class Claim:
    key: str
    section: str
    title: str
    text: str
    claim_hash: str
    evidence: list[Evidence]


def section_items(guide: CityGuide, section: str) -> list[GuideItem]:
    if section in ("textiles", "food", "architecture", "jewellery_and_crafts"):
        items: list[GuideItem] = getattr(guide.famous_for, section)
    else:
        items = getattr(guide, section)
    return items


def _excerpt(name: str, passage: Passage) -> str:
    text = passage.text
    at = text.lower().find(name.lower())
    if at < 0:
        return text[:EXCERPT_CHARS].strip()
    start = max(0, at - EXCERPT_CHARS // 3)
    return ("…" if start else "") + text[start : start + EXCERPT_CHARS].strip() + "…"


def _evidence(
    name: str, citations: list[str], guide: CityGuide, passages: list[Passage]
) -> list[Evidence]:
    urls = {c.url for c in guide.citations if c.id in citations}
    wanted = normalise(name)
    found = [
        Evidence(p.id, p.heading, p.source_url, _excerpt(name, p))
        for p in passages
        if p.source_url in urls and wanted and wanted in normalise(p.text)
    ]
    return found[:3]


def claims_of(guide: CityGuide, passages: list[Passage]) -> list[Claim]:
    claims: list[Claim] = [
        Claim("summary", "summary", "Summary", guide.summary, digest(guide.summary), [])
    ]
    for section in ITEM_SECTIONS:
        for item in section_items(guide, section):
            text = f"{item.name}: {item.why}" + (f" ({item.area})" if item.area else "")
            claims.append(
                Claim(
                    f"{section}:{normalise(item.name)}",
                    section,
                    item.name,
                    text,
                    digest(text),
                    _evidence(item.name, item.citations, guide, passages),
                )
            )
    for event in guide.events:
        text = f"{event.name} ({event.when}): {event.note}"
        claims.append(
            Claim(
                f"events:{normalise(event.name)}",
                "events",
                event.name,
                text,
                digest(text),
                _evidence(event.name, event.citations, guide, passages),
            )
        )
    for tip in guide.tips:
        claims.append(Claim(f"tips:{digest(tip)}", "tips", tip[:40], tip, digest(tip), []))
    return claims


def status_of(claim: Claim, state: ReviewState) -> Status:
    decision = state.decisions.get(claim.key)
    if decision is None or decision.claim_hash != claim.claim_hash:
        return "pending"
    return "approved" if decision.status == "approved" else "rejected"


def decide(
    state: ReviewState,
    claim: Claim,
    status: Literal["approved", "rejected"],
    reviewer: str,
    now: datetime,
    note: str | None = None,
) -> None:
    state.decisions[claim.key] = Decision(
        status=status,
        claim_hash=claim.claim_hash,
        reviewer=reviewer,
        decided_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        note=note,
    )


def apply_review(guide: CityGuide, claims: list[Claim], state: ReviewState) -> CityGuide:
    """The guide without anything the reviewer rejected."""
    rejected = {c.key for c in claims if status_of(c, state) == "rejected"}

    def keep(section: str, items: list[GuideItem]) -> list[GuideItem]:
        return [i for i in items if f"{section}:{normalise(i.name)}" not in rejected]

    f = guide.famous_for
    events: list[GuideEvent] = [
        e for e in guide.events if f"events:{normalise(e.name)}" not in rejected
    ]
    return guide.model_copy(
        update={
            "famous_for": FamousFor(
                textiles=keep("textiles", f.textiles),
                food=keep("food", f.food),
                architecture=keep("architecture", f.architecture),
                jewellery_and_crafts=keep("jewellery_and_crafts", f.jewellery_and_crafts),
            ),
            "history_and_faith": keep("history_and_faith", guide.history_and_faith),
            "eat": keep("eat", guide.eat),
            "shop": keep("shop", guide.shop),
            "events": events,
            "tips": [t for t in guide.tips if f"tips:{digest(t)}" not in rejected],
        }
    )
