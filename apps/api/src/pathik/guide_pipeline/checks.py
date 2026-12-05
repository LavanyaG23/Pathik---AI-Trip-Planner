"""Deterministic checks on a drafted guide. They do not trust the model, and run again at publish.

An item is dropped, with the reason recorded, when it cannot be traced to its sources:

- its name does not appear in the passages it cites (so a shop, dish or place cannot be invented);
- eating and shopping places do not come from the listings sections of the travel guide;
- it calls something the best, oldest or most famous, and no cited passage says so;
- its text is too long, or copies a long run of words from a source;
- an event names a month that none of its sources mention.
"""

import re
import unicodedata
from dataclasses import dataclass, field

from pathik.domain.guides import CityGuide, FamousFor, GuideEvent, GuideItem, validate_guide
from pathik.guide_pipeline.passages import Passage

MAX_WHY_CHARS = 300
MAX_NOTE_CHARS = 300
MAX_SUMMARY_CHARS = 700
MAX_TIP_CHARS = 200
COPY_RUN_WORDS = 12

SUPERLATIVES = re.compile(
    r"\b(best|most famous|oldest|finest|greatest|largest|biggest|world famous|unmatched"
    r"|unrivalled)\b"
)
MONTHS = (
    "january february march april may june july august september october november december"
).split()


def normalise(text: str) -> str:
    """Lower case, accents and punctuation removed, single spaces: for comparing wording."""
    stripped = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", stripped.lower()).split())


def _runs(words: list[str], size: int) -> set[tuple[str, ...]]:
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


@dataclass(frozen=True)
class Dropped:
    section: str
    name: str
    reason: str


@dataclass
class CheckResult:
    guide: CityGuide
    dropped: list[Dropped] = field(default_factory=list)
    # Things that cannot be fixed by dropping an item, and block publishing.
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


class _Evidence:
    """The passages of the guide, normalised once, looked up by citation."""

    def __init__(self, guide: CityGuide, passages: list[Passage]) -> None:
        self._url_of = {c.id: c.url for c in guide.citations}
        self._passages = [(p, normalise(p.text)) for p in passages]
        self._copy_runs = {p.id: _runs(text.split(), COPY_RUN_WORDS) for p, text in self._passages}

    def cited(self, citations: list[str], theme: str | None = None) -> list[tuple[Passage, str]]:
        urls = {self._url_of[c] for c in citations if c in self._url_of}
        return [
            (p, text)
            for p, text in self._passages
            if p.source_url in urls and (theme is None or p.theme == theme)
        ]

    def copied_from(self, text: str, within: list[tuple[Passage, str]] | None = None) -> bool:
        words = normalise(text).split()
        if len(words) < COPY_RUN_WORDS:
            return False
        mine = _runs(words, COPY_RUN_WORDS)
        for passage, _ in within if within is not None else self._passages:
            if mine & self._copy_runs[passage.id]:
                return True
        return False


def _why_problem(text: str, evidence: list[tuple[Passage, str]], all_: _Evidence) -> str | None:
    if not text.strip():
        return "no description"
    if len(text) > MAX_WHY_CHARS:
        return f"description is longer than {MAX_WHY_CHARS} characters"
    for match in SUPERLATIVES.finditer(normalise(text)):
        if not any(match.group(0) in passage_text for _, passage_text in evidence):
            return f"says '{match.group(0)}' but no cited passage does"
    if all_.copied_from(text, evidence):
        return f"copies {COPY_RUN_WORDS} or more words in a row from its source"
    return None


def _check_item(item: GuideItem, evidence: _Evidence, theme: str | None) -> str | None:
    name = normalise(item.name)
    if not name:
        return "no name"
    cited = evidence.cited(item.citations, theme)
    if not cited:
        return (
            f"no cited passage is from the {theme} listings"
            if theme
            else "none of its citations has a source passage"
        )
    if not any(name in text for _, text in cited):
        return "its name does not appear in the cited passages"
    return _why_problem(item.why, cited, evidence)


def _check_event(event: GuideEvent, evidence: _Evidence) -> str | None:
    cited = evidence.cited(event.citations)
    if not cited:
        return "none of its citations has a source passage"
    if not any(normalise(event.name) in text for _, text in cited):
        return "its name does not appear in the cited passages"
    months = [m for m in MONTHS if re.search(rf"\b{m}\b", normalise(event.when))]
    if any(not any(m in text.split() for _, text in cited) for m in months):
        return "the month it names is not in the cited passages"
    if len(event.note) > MAX_NOTE_CHARS:
        return f"note is longer than {MAX_NOTE_CHARS} characters"
    if evidence.copied_from(event.note, cited):
        return f"copies {COPY_RUN_WORDS} or more words in a row from its source"
    return None


def check_guide(guide: CityGuide, passages: list[Passage]) -> CheckResult:
    """Drop what cannot be traced to its sources, and report what is wrong with the rest."""
    guide = validate_guide(guide)
    evidence = _Evidence(guide, passages)
    dropped: list[Dropped] = []

    def keep(section: str, items: list[GuideItem], theme: str | None = None) -> list[GuideItem]:
        kept: list[GuideItem] = []
        for item in items:
            reason = _check_item(item, evidence, theme)
            if reason:
                dropped.append(Dropped(section, item.name, reason))
            else:
                kept.append(item)
        return kept

    events: list[GuideEvent] = []
    for event in guide.events:
        reason = _check_event(event, evidence)
        if reason:
            dropped.append(Dropped("events", event.name, reason))
        else:
            events.append(event)

    cleaned = guide.model_copy(
        update={
            "famous_for": FamousFor(
                textiles=keep("textiles", guide.famous_for.textiles),
                food=keep("food", guide.famous_for.food),
                architecture=keep("architecture", guide.famous_for.architecture),
                jewellery_and_crafts=keep(
                    "jewellery_and_crafts", guide.famous_for.jewellery_and_crafts
                ),
            ),
            "history_and_faith": keep("history_and_faith", guide.history_and_faith),
            "eat": keep("eat", guide.eat, "eat"),
            "shop": keep("shop", guide.shop, "shopping"),
            "events": events,
        }
    )

    problems: list[str] = []
    if not guide.summary.strip():
        problems.append("the summary is empty")
    if len(guide.summary) > MAX_SUMMARY_CHARS:
        problems.append(f"the summary is longer than {MAX_SUMMARY_CHARS} characters")
    if evidence.copied_from(guide.summary):
        problems.append(f"the summary copies {COPY_RUN_WORDS} or more words from a source")
    tips: list[str] = []
    for tip in guide.tips:
        if len(tip) > MAX_TIP_CHARS or evidence.copied_from(tip):
            dropped.append(Dropped("tips", tip[:40], "too long or copied from a source"))
        else:
            tips.append(tip)
    cleaned = cleaned.model_copy(update={"tips": tips})
    return CheckResult(cleaned, dropped, problems)
