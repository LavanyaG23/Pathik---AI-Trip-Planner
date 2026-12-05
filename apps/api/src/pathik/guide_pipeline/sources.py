"""Fetching source text from Wikipedia and Wikivoyage.

Both are CC BY-SA 4.0. The pipeline stores the revision it read, so a reviewer can open exactly
the text a claim came from, and the published guide can attribute it.
"""

from datetime import datetime
from typing import Any, Protocol
from urllib.parse import quote, urlsplit

from pathik.guide_pipeline.passages import Passage, to_passages
from pathik.guide_pipeline.registry import CityEntry

LICENSE = "CC BY-SA 4.0"


class JsonFetcher(Protocol):
    """What the pipeline needs from an HTTP client. ``ProviderClient`` provides it."""

    async def get_json(
        self,
        url: str,
        params: dict[str, str] | None = None,
        *,
        ttl: float = ...,
        headers: dict[str, str] | None = ...,
    ) -> Any: ...


class SourceNotFound(Exception):
    pass


async def fetch_page(
    client: JsonFetcher, api_url: str, title: str, user_agent: str
) -> tuple[str, str, str]:
    """``(canonical title, permalink to this revision, plain text)`` of one page."""
    data = await client.get_json(
        api_url,
        {
            "action": "query",
            "format": "json",
            "redirects": "1",
            "titles": title,
            "prop": "extracts|info",
            "explaintext": "1",
            "exsectionformat": "wiki",
            "inprop": "url",
        },
        ttl=3600,
        headers={"Api-User-Agent": user_agent},
    )
    pages = (data.get("query") or {}).get("pages") or {}
    page = next(iter(pages.values()), None)
    if not page or "missing" in page or not page.get("extract"):
        raise SourceNotFound(f"{api_url}: no page named {title!r}")
    origin = "{0.scheme}://{0.netloc}".format(urlsplit(api_url))
    title = quote(page["title"].replace(" ", "_"))
    permalink = f"{origin}/w/index.php?title={title}&oldid={page['lastrevid']}"
    return str(page["title"]), permalink, str(page["extract"])


async def ingest_city(
    client: JsonFetcher,
    city: CityEntry,
    *,
    wikipedia_url: str,
    wikivoyage_url: str,
    user_agent: str,
    now: datetime,
) -> list[Passage]:
    """Passages from the city's Wikipedia article and Wikivoyage guide.

    A source that does not exist is skipped (many small cities have no Wikivoyage page); no
    sources at all is an error, since there is nothing to build a guide from.
    """
    retrieved = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    passages: list[Passage] = []
    for source, api_url, title, publisher in (
        ("wikipedia", wikipedia_url, city.wikipedia, "Wikipedia"),
        ("wikivoyage", wikivoyage_url, city.wikivoyage, "Wikivoyage"),
    ):
        try:
            canonical, url, text = await fetch_page(client, api_url, title, user_agent)
        except SourceNotFound:
            continue
        passages += to_passages(
            city_id=city.id,
            source=source,
            title=canonical,
            url=url,
            publisher=publisher,
            license_=LICENSE,
            extract=text,
            retrieved_at=retrieved,
        )
    if not passages:
        raise SourceNotFound(f"no source pages found for {city.name}")
    return passages
