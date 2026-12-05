"""Source passages: the vetted text a guide may draw on.

A passage is a short piece of one source page, tagged with a theme, and it keeps what the licence
asks for: where it came from, which revision, who published it and under what terms.
"""

import hashlib
import re
from typing import Literal

from pydantic import BaseModel

Theme = Literal[
    "overview",
    "history",
    "faith",
    "architecture",
    "textiles",
    "food",
    "jewellery_crafts",
    "eat",
    "shopping",
    "events",
    "tips",
]

MAX_PASSAGE_CHARS = 1500

# Sections that carry no knowledge worth citing.
SKIPPED_HEADINGS = {
    "see also",
    "references",
    "external links",
    "notes",
    "further reading",
    "bibliography",
    "gallery",
    "sources",
    "footnotes",
    "citations",
    "get in",
    "get around",
    "sleep",
    "connect",
    "cope",
    "stay safe",
    "stay healthy",
    "go next",
    "respect",
}

# Wikivoyage's fixed headings say what a section is for.
VOYAGE_THEMES: dict[str, Theme] = {
    "understand": "overview",
    "history": "history",
    "culture": "overview",
    "see": "architecture",
    "do": "events",
    "buy": "shopping",
    "shopping": "shopping",
    "eat": "eat",
    "drink": "eat",
    "festivals": "events",
}

# Keyword hints, strongest first, for sections of an encyclopaedia article.
KEYWORD_THEMES: list[tuple[Theme, re.Pattern[str]]] = [
    ("textiles", re.compile(r"textile|silk|saree|sari|weav|brocade|handloom|bandhani|block.print")),
    (
        "jewellery_crafts",
        re.compile(r"jewel|gem|meenakari|kundan|lac\b|bangle|enamel|handicraft|craft"),
    ),
    ("events", re.compile(r"festival|fair\b|celebrat|mela\b")),
    ("food", re.compile(r"cuisine|culinary|street food|sweets|snack|\bfood\b")),
    ("faith", re.compile(r"religio|hindu|pilgrim|spiritual|mytholog|purana|sacred|temple|worship")),
    ("architecture", re.compile(r"architect|ghat|\bfort\b|palace|haveli|monument|heritage|mosque")),
    ("history", re.compile(r"histor|ancient|medieval|colonial|mughal|dynast|empire|\bera\b")),
    ("shopping", re.compile(r"shopping|market|bazaar")),
]

_HEADING = re.compile(r"^(={2,6})\s*(.+?)\s*\1\s*$")


class Passage(BaseModel):
    id: str
    city_id: str
    theme: Theme
    heading: str
    text: str
    source_title: str
    source_url: str
    publisher: str
    license: str
    retrieved_at: str
    content_hash: str


def split_sections(extract: str) -> list[tuple[str, str, str]]:
    """``(top-level heading, heading, text)`` from a plain-text extract with ``== Heading ==``."""
    sections: list[tuple[str, str, list[str]]] = [("", "", [])]
    top = ""
    for line in extract.splitlines():
        match = _HEADING.match(line.strip())
        if match:
            title = match.group(2)
            if len(match.group(1)) == 2:
                top = title
            sections.append((top, title, []))
        else:
            sections[-1][2].append(line)
    result: list[tuple[str, str, str]] = []
    for top_heading, heading, lines in sections:
        text = "\n".join(lines).strip()
        if text:
            result.append((top_heading, heading, text))
    return result


def _chunks(text: str) -> list[str]:
    """Paragraphs joined into pieces no longer than ``MAX_PASSAGE_CHARS``."""
    pieces: list[str] = []
    current = ""
    for paragraph in (p.strip() for p in re.split(r"\n\s*\n|\n", text)):
        if not paragraph:
            continue
        while len(paragraph) > MAX_PASSAGE_CHARS:  # a single very long paragraph
            cut = paragraph.rfind(". ", 0, MAX_PASSAGE_CHARS) + 1 or MAX_PASSAGE_CHARS
            pieces.append(paragraph[:cut].strip())
            paragraph = paragraph[cut:].strip()
        if current and len(current) + len(paragraph) + 1 > MAX_PASSAGE_CHARS:
            pieces.append(current)
            current = ""
        current = f"{current}\n{paragraph}".strip()
    if current:
        pieces.append(current)
    return pieces


def theme_for(source: str, heading: str, text: str, top: str = "") -> Theme | None:
    """The theme of a section, or ``None`` when it is not worth keeping.

    ``top`` is the section's top-level heading: a skipped section (such as "Get in") also skips
    everything under it, and Wikivoyage's fixed top-level headings say what a section is for.
    """
    lowered = heading.lower()
    parent = (top or heading).lower()
    if lowered in SKIPPED_HEADINGS or parent in SKIPPED_HEADINGS:
        return None
    if source == "wikivoyage" and parent in VOYAGE_THEMES:
        return VOYAGE_THEMES[parent]
    if not heading:
        return "overview"
    # What the heading says wins over what the first lines happen to mention.
    for haystack in (lowered, text[:600].lower()):
        for theme, pattern in KEYWORD_THEMES:
            if pattern.search(haystack):
                return theme
    return "overview"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "lead"


def digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def to_passages(
    *,
    city_id: str,
    source: str,
    title: str,
    url: str,
    publisher: str,
    license_: str,
    extract: str,
    retrieved_at: str,
) -> list[Passage]:
    code = "wp" if source == "wikipedia" else "wv"
    passages: list[Passage] = []
    seen: dict[str, int] = {}
    for top, heading, text in split_sections(extract):
        theme = theme_for(source, heading, text, top)
        if theme is None:
            continue
        base = f"{code}-{slug(heading)}"
        for chunk in _chunks(text):
            seen[base] = seen.get(base, 0) + 1
            passages.append(
                Passage(
                    id=f"{base}-{seen[base]}",
                    city_id=city_id,
                    theme=theme,
                    heading=heading or "Introduction",
                    text=chunk,
                    source_title=f"{title} ({publisher})",
                    source_url=url,
                    publisher=publisher,
                    license=license_,
                    retrieved_at=retrieved_at,
                    content_hash=digest(chunk),
                )
            )
    return passages


class Refresh(BaseModel):
    """What changed when a city's sources were fetched again."""

    added: list[str] = []
    changed: list[str] = []
    removed: list[str] = []
    at: str | None = None

    @property
    def any(self) -> bool:
        return bool(self.added or self.changed or self.removed)


def diff_passages(old: list[Passage], new: list[Passage]) -> Refresh:
    before = {p.id: p.content_hash for p in old}
    after = {p.id: p.content_hash for p in new}
    return Refresh(
        added=sorted(after.keys() - before.keys()),
        changed=sorted(k for k in after.keys() & before.keys() if after[k] != before[k]),
        removed=sorted(before.keys() - after.keys()),
    )
