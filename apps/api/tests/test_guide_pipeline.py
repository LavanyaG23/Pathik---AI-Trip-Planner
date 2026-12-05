import json
from collections.abc import Callable, Iterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import auth
from fake_llm import FakeLlm
from fake_providers import FakeProviders
from fastapi.testclient import TestClient
from pathik.adapters.db.models import GuideReportRow
from pathik.api.main import create_app
from pathik.application.llm import Llm
from pathik.core.config import Settings
from pathik.domain.guides import CityGuide, load_guides, review_notice
from pathik.guide_pipeline import cli, pipeline
from pathik.guide_pipeline.checks import check_guide
from pathik.guide_pipeline.drafting import DraftEvent, DraftItem, DraftOutput, to_guide
from pathik.guide_pipeline.passages import (
    diff_passages,
    split_sections,
    theme_for,
    to_passages,
)
from pathik.guide_pipeline.registry import get_city, registry
from pathik.guide_pipeline.review import claims_of, decide, status_of
from pathik.guide_pipeline.sources import SourceNotFound, ingest_city
from pathik.guide_pipeline.workspace import Workspace
from pydantic import SecretStr
from sqlalchemy import select

NOW = datetime(2026, 12, 5, 10, 0, tzinfo=UTC)
CITY = get_city("varanasi")

WIKIPEDIA = """Varanasi is a city on the banks of the Ganges in Uttar Pradesh.

== History ==
The city has been inhabited for thousands of years and is a major centre of pilgrimage.

== Textiles ==
Varanasi is known for Banarasi sarees, woven with silk and gold or silver thread. The weaving is a \
household craft passed down in families of weavers over many generations in the old city.

== Festivals ==
Dev Deepawali is observed in November, when the ghats are lit with lamps.

== References ==
1. A book.
"""

WIKIVOYAGE = """== Understand ==
Varanasi is among the oldest living cities in the world.

== Eat ==
Kachori Sabzi is a popular breakfast at Kachori Gali near the Vishwanath temple.

== Buy ==
Vishwanath Gali sells brass items, bangles and silk goods to pilgrims.
"""


class FakeWikimedia:
    def __init__(self, pages: dict[str, dict[str, Any]]) -> None:
        self.pages = pages
        self.calls: list[dict[str, str]] = []

    async def get_json(
        self,
        url: str,
        params: dict[str, str] | None = None,
        *,
        ttl: float = 0,
        headers: dict[str, str] | None = None,
    ) -> Any:
        assert params is not None
        self.calls.append({"url": url, **params})
        page = self.pages.get((url, params["titles"]))  # type: ignore[call-overload]
        if page is None:
            return {"query": {"pages": {"-1": {"title": params["titles"], "missing": ""}}}}
        return {"query": {"pages": {"1": page}}}


def wiki_client(with_voyage: bool = True) -> FakeWikimedia:
    pages: dict[Any, Any] = {
        ("https://wp.test/api", "Varanasi"): {
            "title": "Varanasi",
            "extract": WIKIPEDIA,
            "lastrevid": 111,
        }
    }
    if with_voyage:
        pages[("https://wv.test/api", "Varanasi")] = {
            "title": "Varanasi",
            "extract": WIKIVOYAGE,
            "lastrevid": 222,
        }
    return FakeWikimedia(pages)


async def ingested(ws: Workspace, with_voyage: bool = True) -> None:
    settings = Settings(
        environment="test",
        wikipedia_url="https://wp.test/api",
        wikivoyage_url="https://wv.test/api",
    )
    await pipeline.ingest(ws, wiki_client(with_voyage), CITY, settings, NOW)


# --- passages and sources -----------------------------------------------------------------------


def test_sections_are_split_and_themed() -> None:
    sections = {heading: text for _, heading, text in split_sections(WIKIPEDIA)}
    assert set(sections) == {"", "History", "Textiles", "Festivals", "References"}
    assert theme_for("wikipedia", "", sections[""]) == "overview"
    assert theme_for("wikipedia", "History", sections["History"]) == "history"
    assert theme_for("wikipedia", "Textiles", sections["Textiles"]) == "textiles"
    assert theme_for("wikipedia", "Festivals", sections["Festivals"]) == "events"
    assert theme_for("wikipedia", "References", "1. A book.") is None
    assert theme_for("wikivoyage", "Eat", "x") == "eat"
    assert theme_for("wikivoyage", "Buy", "x") == "shopping"
    assert theme_for("wikivoyage", "Get in", "x") is None
    # Everything under a skipped or fixed top-level heading follows it.
    assert theme_for("wikivoyage", "By plane", "x", top="Get in") is None
    assert theme_for("wikivoyage", "Ghats", "x", top="See") == "architecture"
    assert theme_for("wikivoyage", "Street food", "x", top="Eat") == "eat"
    nested = split_sections("== See ==\nIntro\n=== Ghats ===\nSteps to the river")
    assert [(top, heading) for top, heading, _ in nested] == [("See", "See"), ("See", "Ghats")]


def test_passages_keep_their_licence_and_are_short() -> None:
    long_text = "\n".join(
        f"Sentence number {i} is about the city and its river." * 3 for i in range(60)
    )
    passages = to_passages(
        city_id="varanasi",
        source="wikipedia",
        title="Varanasi",
        url="https://wp.test/w/index.php?title=Varanasi&oldid=1",
        publisher="Wikipedia",
        license_="CC BY-SA 4.0",
        extract=f"== History ==\n{long_text}",
        retrieved_at="2026-12-05T10:00:00Z",
    )
    assert len(passages) > 1
    assert all(len(p.text) <= 1500 for p in passages)
    assert len({p.id for p in passages}) == len(passages)
    assert {p.license for p in passages} == {"CC BY-SA 4.0"}
    assert passages[0].source_title == "Varanasi (Wikipedia)"


async def test_ingest_reads_both_sources_and_reports_what_changed(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    await ingested(ws)
    passages = ws.passages("varanasi")
    assert {p.publisher for p in passages} == {"Wikipedia", "Wikivoyage"}
    assert any(p.source_url.endswith("oldid=111") for p in passages)
    assert {"eat", "shopping", "textiles", "history", "events"} <= {p.theme for p in passages}
    assert ws.refresh("varanasi") is not None and ws.refresh("varanasi").added  # type: ignore[union-attr]

    # Fetching again changes nothing; an edited source shows up as changed.
    await ingested(ws)
    assert not ws.refresh("varanasi").any  # type: ignore[union-attr]
    edited = [p.model_copy(update={"content_hash": "different"}) for p in passages[:1]]
    assert diff_passages(passages, edited + passages[1:]).changed == [passages[0].id]


async def test_a_missing_wikivoyage_page_is_skipped_but_no_sources_is_an_error(
    tmp_path: Path,
) -> None:
    ws = Workspace(tmp_path)
    await ingested(ws, with_voyage=False)
    assert {p.publisher for p in ws.passages("varanasi")} == {"Wikipedia"}
    with pytest.raises(SourceNotFound):
        await ingest_city(
            FakeWikimedia({}),
            CITY,
            wikipedia_url="https://wp.test/api",
            wikivoyage_url="https://wv.test/api",
            user_agent="test",
            now=NOW,
        )


# --- drafting and checks ------------------------------------------------------------------------


def passage_id(ws: Workspace, source: str, heading: str) -> str:
    return next(
        p.id
        for p in ws.passages("varanasi")
        if p.publisher.lower() == source and p.heading.lower() == heading
    )


def good_output(ws: Workspace) -> DraftOutput:
    return DraftOutput(
        summary="Varanasi is an ancient river city known for pilgrimage, silk and lamps.",
        textiles=[
            DraftItem(
                name="Banarasi sarees",
                why="Silk sarees woven with gold or silver thread.",
                passages=[passage_id(ws, "wikipedia", "textiles")],
            ),
            # A made-up name, a made-up passage id and an unsupported superlative.
            DraftItem(
                name="Kashi Velvet",
                why="A fabric.",
                passages=[passage_id(ws, "wikipedia", "textiles")],
            ),
            DraftItem(name="Banarasi sarees", why="Silk.", passages=["wp-nothing-9"]),
            DraftItem(
                name="Banarasi sarees",
                why="The finest sarees anywhere.",
                passages=[passage_id(ws, "wikipedia", "textiles")],
            ),
        ],
        eat=[
            DraftItem(
                name="Kachori Sabzi",
                why="A popular breakfast near the temple.",
                area="Kachori Gali",
                passages=[passage_id(ws, "wikivoyage", "eat")],
            ),
            # Named in the Wikipedia text but not in an eating listing: not allowed.
            DraftItem(
                name="Banarasi sarees",
                why="Not food.",
                passages=[passage_id(ws, "wikipedia", "textiles")],
            ),
        ],
        shop=[
            DraftItem(
                name="Vishwanath Gali",
                why="A lane of brass, bangles and silk goods.",
                passages=[passage_id(ws, "wikivoyage", "buy")],
            )
        ],
        history_and_faith=[
            DraftItem(
                name="Varanasi",
                why="Copies: "
                + "the city has been inhabited for thousands of years and is a major "
                "centre of pilgrimage",
                passages=[passage_id(ws, "wikipedia", "history")],
            )
        ],
        events=[
            DraftEvent(
                name="Dev Deepawali",
                when="November",
                note="The ghats are lit with lamps; the date follows the lunar calendar.",
                passages=[passage_id(ws, "wikipedia", "festivals")],
            ),
            DraftEvent(
                name="Dev Deepawali",
                when="March",
                note="Wrong month.",
                passages=[passage_id(ws, "wikipedia", "festivals")],
            ),
        ],
        tips=["Confirm festival dates locally; they follow the lunar calendar."],
    )


async def test_the_checks_keep_what_is_sourced_and_say_why_the_rest_was_dropped(
    tmp_path: Path,
) -> None:
    ws = Workspace(tmp_path)
    await ingested(ws)
    guide = to_guide(good_output(ws), CITY, ws.passages("varanasi"), NOW)
    result = check_guide(guide, ws.passages("varanasi"))

    assert [i.name for i in result.guide.famous_for.textiles] == ["Banarasi sarees"]
    assert [i.name for i in result.guide.eat] == ["Kachori Sabzi"]
    assert [i.name for i in result.guide.shop] == ["Vishwanath Gali"]
    assert [e.when for e in result.guide.events] == ["November"]
    assert result.guide.history_and_faith == []
    reasons = {(d.section, d.name): d.reason for d in result.dropped}
    assert "does not appear" in reasons[("textiles", "Kashi Velvet")]
    assert any("finest" in r for (s, _), r in reasons.items() if s == "textiles")
    assert "listings" in reasons[("eat", "Banarasi sarees")]
    assert "copies" in reasons[("history_and_faith", "Varanasi")]
    assert "month" in reasons[("events", "Dev Deepawali")]
    assert result.ok
    # Citations point at the exact revisions read, with their licence.
    assert {c.license for c in result.guide.citations} == {"CC BY-SA 4.0"}
    assert any("oldid=222" in c.url for c in result.guide.citations)


async def test_a_summary_that_copies_a_source_blocks_publishing(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    await ingested(ws)
    output = DraftOutput(
        summary=(
            "The city has been inhabited for thousands of years and is a major centre of pilgrimage"
        )
    )
    result = check_guide(
        to_guide(output, CITY, ws.passages("varanasi"), NOW), ws.passages("varanasi")
    )
    assert not result.ok


async def test_drafting_needs_the_model_unless_a_skeleton_is_asked_for(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    await ingested(ws)
    with pytest.raises(pipeline.PipelineError, match="language model"):
        await pipeline.draft(ws, Llm(None), CITY, NOW)
    result = await pipeline.draft(ws, None, CITY, NOW, skeleton=True)
    assert result.guide.famous_for.textiles == [] and result.guide.citations
    llm = Llm(FakeLlm({DraftOutput: lambda _user: good_output(ws)}))
    await pipeline.draft(ws, llm, CITY, NOW)
    assert ws.draft("varanasi").eat[0].name == "Kachori Sabzi"  # type: ignore[union-attr]


async def test_passages_reach_the_model_as_fenced_data(tmp_path: Path) -> None:
    ws = Workspace(tmp_path)
    await ingested(ws)
    fake = FakeLlm({DraftOutput: lambda _user: good_output(ws)})
    await pipeline.draft(ws, Llm(fake), CITY, NOW)
    (_prompt, user) = fake.calls[0]
    assert "<passages>" in user and "Kachori Sabzi" in user


# --- review and publishing ----------------------------------------------------------------------


async def drafted(tmp_path: Path) -> Workspace:
    ws = Workspace(tmp_path / "work")
    await ingested(ws)
    llm = Llm(FakeLlm({DraftOutput: lambda _user: good_output(ws)}))
    await pipeline.draft(ws, llm, CITY, NOW)
    return ws


def judge_all(ws: Workspace, verdicts: dict[str, str] | None = None) -> None:
    result = pipeline.check(ws, "varanasi")
    state = ws.review("varanasi")
    for claim in claims_of(result.guide, ws.passages("varanasi")):
        verdict = (verdicts or {}).get(claim.key, "approved")
        decide(state, claim, verdict, "Asha", NOW)  # type: ignore[arg-type]
    ws.save_review("varanasi", state)


async def test_a_reviewed_guide_needs_every_claim_judged(tmp_path: Path) -> None:
    ws = await drafted(tmp_path)
    out = tmp_path / "published"
    with pytest.raises(pipeline.PipelineError, match="waiting for review"):
        pipeline.publish(ws, "varanasi", out, now=NOW, reviewer="Asha")

    claims = claims_of(pipeline.check(ws, "varanasi").guide, ws.passages("varanasi"))
    eat_key = next(c.key for c in claims if c.section == "eat")
    assert next(c for c in claims if c.key == eat_key).evidence[0].heading == "Eat"
    judge_all(ws, {eat_key: "rejected"})
    guide = pipeline.publish(ws, "varanasi", out, now=NOW, reviewer="Asha")

    assert guide.status == "ready" and guide.review.reviewed and guide.review.reviewer == "Asha"
    assert guide.eat == [] and guide.shop and guide.tips
    served = load_guides(out)["varanasi"]
    assert served.review.reviewed and "Reviewed by Asha on 2026-12-05" in review_notice(served)


async def test_editing_a_claim_after_review_makes_it_pending_again(tmp_path: Path) -> None:
    ws = await drafted(tmp_path)
    judge_all(ws)
    draft = ws.draft("varanasi")
    assert draft is not None
    edited = draft.model_copy(
        update={"summary": "Varanasi is an ancient city on the Ganges known for pilgrimage."}
    )
    ws.save_draft("varanasi", edited)
    state = ws.review("varanasi")
    claims = claims_of(edited, ws.passages("varanasi"))
    assert status_of(claims[0], state) == "pending"
    with pytest.raises(pipeline.PipelineError, match="waiting for review"):
        pipeline.publish(ws, "varanasi", tmp_path / "out", now=NOW, reviewer="Asha")


async def test_a_rejected_summary_blocks_publishing(tmp_path: Path) -> None:
    ws = await drafted(tmp_path)
    judge_all(ws, {"summary": "rejected"})
    with pytest.raises(pipeline.PipelineError, match="summary"):
        pipeline.publish(ws, "varanasi", tmp_path / "out", now=NOW, reviewer="Asha")


async def test_changed_sources_block_a_reviewed_publish_until_redrafted(tmp_path: Path) -> None:
    ws = await drafted(tmp_path)
    judge_all(ws)
    refresh = ws.refresh("varanasi")
    assert refresh is not None
    changed = refresh.model_copy(update={"changed": ["wp-history-1"]})
    ws.save_refresh("varanasi", changed, datetime(2026, 12, 6, tzinfo=UTC))
    with pytest.raises(pipeline.PipelineError, match="sources changed"):
        pipeline.publish(ws, "varanasi", tmp_path / "out", now=NOW, reviewer="Asha")


async def test_an_unreviewed_guide_is_published_as_limited_without_tips(tmp_path: Path) -> None:
    ws = await drafted(tmp_path)
    out = tmp_path / "out"
    guide = pipeline.publish(ws, "varanasi", out, now=NOW, unreviewed=True)
    assert guide.status == "limited" and not guide.review.reviewed and guide.tips == []
    assert "not been reviewed" in review_notice(load_guides(out)["varanasi"])
    with pytest.raises(pipeline.PipelineError, match="--reviewer"):
        pipeline.publish(ws, "varanasi", out, now=NOW)
    assert pipeline.unpublish("varanasi", out) and not pipeline.unpublish("varanasi", out)
    assert load_guides(out)["varanasi"].status == "draft"  # the prototype is served again


def test_published_guides_replace_the_prototype_for_that_city(tmp_path: Path) -> None:
    prototype = load_guides(tmp_path / "none")["jaipur"]
    replacement = prototype.model_copy(update={"summary": "Replaced.", "status": "ready"})
    (tmp_path / "jaipur.json").write_text(replacement.model_dump_json(), encoding="utf-8")
    guides = load_guides(tmp_path)
    assert guides["jaipur"].summary == "Replaced." and guides["varanasi"].summary != "Replaced."


# --- command line -------------------------------------------------------------------------------


def run_cli(tmp_path: Path, *argv: str, answers: list[str] | None = None) -> tuple[int, list[str]]:
    lines: list[str] = []
    replies = iter(answers or [])
    code = cli.main(
        ["--workspace", str(tmp_path / "work"), "--published", str(tmp_path / "pub"), *argv],
        settings=Settings(
            environment="test",
            wikipedia_url="https://wp.test/api",
            wikivoyage_url="https://wv.test/api",
        ),
        ask=lambda _prompt: next(replies),
        out=lines.append,
        now=lambda: NOW,
    )
    return code, lines


def test_the_command_line_runs_the_whole_flow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = wiki_client()

    @asynccontextmanager
    async def fake_fetcher(_settings: Settings) -> Any:
        yield client

    monkeypatch.setattr(cli, "_fetcher", fake_fetcher)
    monkeypatch.setattr(cli, "_llm", lambda _s: None)

    assert run_cli(tmp_path, "ingest", "varanasi")[0] == 0
    code, lines = run_cli(tmp_path, "draft", "varanasi")
    assert code == 1  # no model and no --skeleton
    assert run_cli(tmp_path, "draft", "varanasi", "--skeleton")[0] == 0

    ws = Workspace(tmp_path / "work")
    ws.save_draft("varanasi", to_guide(good_output(ws), CITY, ws.passages("varanasi"), NOW))
    code, lines = run_cli(tmp_path, "check", "varanasi")
    assert code == 0 and any("Kashi Velvet" in line for line in lines)

    code, lines = run_cli(tmp_path, "review", "varanasi", "--reviewer", "Asha", "--list")
    assert any("source: Eat" in line for line in lines)
    key = next(
        line.split("key:")[1].strip()
        for line in lines
        if line.strip().startswith("key:") and "eat:" in line
    )
    assert run_cli(tmp_path, "decide", "varanasi", key, "reject", "--reviewer", "Asha")[0] == 0

    # Walk the remaining claims: skip one, approve the rest.
    claims = len(claims_of(pipeline.check(ws, "varanasi").guide, ws.passages("varanasi")))
    code, lines = run_cli(
        tmp_path, "review", "varanasi", "--reviewer", "Asha", answers=["s"] + ["a"] * claims
    )
    assert any("still waiting" in line for line in lines)
    assert run_cli(tmp_path, "publish", "varanasi", "--reviewer", "Asha")[0] == 1
    run_cli(tmp_path, "review", "varanasi", "--reviewer", "Asha", answers=["a"] * 2)
    code, lines = run_cli(tmp_path, "publish", "varanasi", "--reviewer", "Asha")
    assert code == 0, lines
    published = json.loads((tmp_path / "pub" / "varanasi.json").read_text(encoding="utf-8"))
    assert published["status"] == "ready" and published["review"]["reviewer"] == "Asha"
    assert CityGuide.model_validate(published).eat == []

    code, lines = run_cli(tmp_path, "status")
    assert any(line.startswith("varanasi") and line.rstrip().endswith("yes") for line in lines)
    assert run_cli(tmp_path, "unpublish", "varanasi")[0] == 0
    assert not (tmp_path / "pub" / "varanasi.json").exists()


def test_unknown_cities_and_missing_steps_fail_with_a_message(tmp_path: Path) -> None:
    assert run_cli(tmp_path, "check", "atlantis")[0] == 1
    assert run_cli(tmp_path, "check", "varanasi")[0] == 1
    assert run_cli(tmp_path, "ingest")[0] == 1
    assert len(registry()) == 10


# --- reader reports -----------------------------------------------------------------------------


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    settings = Settings(
        environment="test",
        database_url=f"sqlite+aiosqlite:///{tmp_path / 'reports.db'}",
        log_level="WARNING",
        guest_jwt_secret=SecretStr("test-guest-secret-0123456789-0123456789"),
        rate_limit_guide_reports_per_day=2,
    )
    with TestClient(create_app(settings, FakeProviders())) as client:
        yield client


def test_readers_can_report_a_guide_item(api: TestClient) -> None:
    headers = auth(api.post("/v1/auth/guest").json()["access_token"])
    report = {"item_name": "Blue Lassi", "issue": "closed", "comment": "  Shop has shut  "}
    assert (
        api.post("/v1/cities/varanasi/guide/feedback", json=report, headers=headers).status_code
        == 204
    )

    async def stored() -> list[GuideReportRow]:
        async with api.app.state.db.session_factory() as session:  # type: ignore[attr-defined]
            return list((await session.scalars(select(GuideReportRow))).all())

    (row,) = api.portal.call(stored)  # type: ignore[union-attr]
    assert (row.city_id, row.item_name, row.issue, row.comment) == (
        "varanasi",
        "Blue Lassi",
        "closed",
        "Shop has shut",
    )
    assert row.user_id and row.resolved_at is None

    # Reviewers see open reports from the command line, and close them once dealt with.
    settings = api.app.state.settings  # type: ignore[attr-defined]
    lines: list[str] = []
    assert cli.main(["reports", "--city", "varanasi"], settings=settings, out=lines.append) == 0
    assert any("Blue Lassi" in line for line in lines) and "1 open reports" in lines[0]
    assert cli.main(["resolve", row.id], settings=settings, out=lines.append) == 0
    assert cli.main(["resolve", row.id], settings=settings, out=lines.append) == 1
    lines.clear()
    cli.main(["reports"], settings=settings, out=lines.append)
    assert lines == ["0 open reports"]


def test_guide_reports_are_validated_and_limited(api: TestClient) -> None:
    headers = auth(api.post("/v1/auth/guest").json()["access_token"])
    url = "/v1/cities/varanasi/guide/feedback"
    ok = {"item_name": "Blue Lassi", "issue": "wrong"}
    assert (
        api.post("/v1/cities/atlantis/guide/feedback", json=ok, headers=headers).status_code == 404
    )
    assert api.post(url, json={**ok, "issue": "meh"}, headers=headers).status_code == 422
    assert api.post(url, json={"issue": "wrong"}, headers=headers).status_code == 422
    assert api.post(url, json=ok).status_code == 401
    codes: Callable[[], int] = lambda: api.post(url, json=ok, headers=headers).status_code  # noqa: E731
    assert [codes(), codes(), codes()] == [204, 204, 429]
