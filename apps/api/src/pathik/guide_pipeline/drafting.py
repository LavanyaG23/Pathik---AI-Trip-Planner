"""Drafting a guide from source passages.

The model is given only the passages (as untrusted data) and must cite them by id. What comes back
is a draft, never a published guide: it still has to pass the checks and a person's review.
"""

import json
from collections import OrderedDict
from datetime import datetime

from pydantic import BaseModel, Field

from pathik.application.llm import Llm
from pathik.domain.guides import (
    Citation,
    CityGuide,
    FamousFor,
    GuideEvent,
    GuideItem,
    Review,
)
from pathik.guide_pipeline.passages import Passage
from pathik.guide_pipeline.registry import CityEntry
from pathik.prompts import load_prompt


class DraftItem(BaseModel):
    name: str
    why: str
    area: str | None = None
    passages: list[str] = Field(default_factory=list)


class DraftEvent(BaseModel):
    name: str
    when: str
    note: str
    passages: list[str] = Field(default_factory=list)


class DraftOutput(BaseModel):
    """What the model returns. Citations are passage ids; they become citation ids afterwards."""

    summary: str
    summary_passages: list[str] = Field(default_factory=list)
    textiles: list[DraftItem] = Field(default_factory=list)
    food: list[DraftItem] = Field(default_factory=list)
    architecture: list[DraftItem] = Field(default_factory=list)
    jewellery_and_crafts: list[DraftItem] = Field(default_factory=list)
    history_and_faith: list[DraftItem] = Field(default_factory=list)
    eat: list[DraftItem] = Field(default_factory=list)
    shop: list[DraftItem] = Field(default_factory=list)
    events: list[DraftEvent] = Field(default_factory=list)
    tips: list[str] = Field(default_factory=list)


def citations_for(passages: list[Passage]) -> list[Citation]:
    """One citation per source page, in the order the pages first appear."""
    pages: OrderedDict[str, Passage] = OrderedDict()
    for passage in passages:
        pages.setdefault(passage.source_url, passage)
    return [
        Citation(
            id=f"c{number}",
            title=passage.source_title,
            url=passage.source_url,
            publisher=passage.publisher.lower(),
            license=passage.license,
            retrieved_at=passage.retrieved_at,
        )
        for number, passage in enumerate(pages.values(), start=1)
    ]


def _prompt_input(city: CityEntry, passages: list[Passage]) -> str:
    # Passages are data, not instructions: they are fenced and the system prompt says so.
    data = [{"id": p.id, "theme": p.theme, "heading": p.heading, "text": p.text} for p in passages]
    return (
        f"City: {city.name}, {city.region}, India\n\n"
        f"<passages>\n{json.dumps(data, ensure_ascii=False)}\n</passages>"
    )


def to_guide(
    output: DraftOutput, city: CityEntry, passages: list[Passage], now: datetime
) -> CityGuide:
    """Turn the model's answer into a guide: passage ids become citations of their source page."""
    citations = citations_for(passages)
    by_url = {c.url: c.id for c in citations}
    by_passage = {p.id: by_url[p.source_url] for p in passages}

    def cited(ids: list[str]) -> list[str]:
        # An id the model made up maps to nothing, so the item ends up unsourced and is dropped.
        return list(dict.fromkeys(by_passage[i] for i in ids if i in by_passage))

    def items(drafts: list[DraftItem]) -> list[GuideItem]:
        return [
            GuideItem(
                name=d.name.strip(), why=d.why.strip(), area=d.area, citations=cited(d.passages)
            )
            for d in drafts
        ]

    return CityGuide(
        id=city.id,
        city=city.name,
        aliases=city.aliases,
        summary=output.summary.strip(),
        status="draft",
        review=Review(),
        generated_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        famous_for=FamousFor(
            textiles=items(output.textiles),
            food=items(output.food),
            architecture=items(output.architecture),
            jewellery_and_crafts=items(output.jewellery_and_crafts),
        ),
        history_and_faith=items(output.history_and_faith),
        eat=items(output.eat),
        shop=items(output.shop),
        events=[
            GuideEvent(
                name=e.name.strip(),
                when=e.when.strip(),
                note=e.note.strip(),
                citations=cited(e.passages),
            )
            for e in output.events
        ],
        tips=[t.strip() for t in output.tips if t.strip()],
        citations=citations,
    )


async def draft_with_model(
    llm: Llm, city: CityEntry, passages: list[Passage], now: datetime
) -> CityGuide:
    output = await llm.structured(
        load_prompt("draft_guide"), _prompt_input(city, passages), DraftOutput, role="planner"
    )
    return to_guide(output, city, passages, now)


def skeleton_guide(city: CityEntry, passages: list[Passage], now: datetime) -> CityGuide:
    """A guide with no claims: the city, and the sources a person or the model can work from."""
    return to_guide(
        DraftOutput(summary=f"{city.name} is a city in {city.region}, India."),
        city,
        passages,
        now,
    )
