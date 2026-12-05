"""Command line for the guide pipeline: ``python -m pathik.guide_pipeline --help``."""

import argparse
import asyncio
import contextlib
import ssl
import sys
from collections.abc import AsyncIterator, Callable
from datetime import datetime
from pathlib import Path

import httpx
import truststore
from sqlalchemy import select, update

from pathik.adapters.db.models import GuideReportRow
from pathik.adapters.db.session import Database
from pathik.adapters.providers.http import ProviderClient
from pathik.application.llm import Llm
from pathik.core.config import Settings, get_settings
from pathik.core.ids import utcnow
from pathik.domain.guides import published_dir
from pathik.guide_pipeline import pipeline
from pathik.guide_pipeline.registry import CityEntry, get_city, registry
from pathik.guide_pipeline.review import Claim, claims_of, decide, status_of
from pathik.guide_pipeline.workspace import Workspace

DEFAULT_WORKSPACE = Path(__file__).resolve().parents[3] / "guide_data"

Ask = Callable[[str], str]
Out = Callable[[str], None]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m pathik.guide_pipeline",
        description="Build, check, review and publish city guides.",
    )
    parser.add_argument("--workspace", type=Path, default=DEFAULT_WORKSPACE)
    parser.add_argument("--published", type=Path, default=None, help="where published guides go")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="every city and how far along its guide is")
    for name, help_text in (
        ("ingest", "fetch source passages (Wikipedia, Wikivoyage)"),
        ("draft", "draft a guide from the passages with the language model"),
        ("check", "run the deterministic checks on the current draft"),
        ("unpublish", "take a published guide down"),
    ):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("city", nargs="?", help="a city id; omit with --all")
        command.add_argument("--all", action="store_true", help="every city in the registry")
        if name == "draft":
            command.add_argument(
                "--skeleton", action="store_true", help="no model: a guide with sources only"
            )

    review = sub.add_parser("review", help="judge each claim next to its source text")
    review.add_argument("city")
    review.add_argument("--reviewer", required=True)
    review.add_argument("--list", action="store_true", help="only show the claims and their state")

    decision = sub.add_parser("decide", help="approve or reject one claim without the prompt")
    decision.add_argument("city")
    decision.add_argument("key")
    decision.add_argument("verdict", choices=["approve", "reject"])
    decision.add_argument("--reviewer", required=True)
    decision.add_argument("--note")

    publish = sub.add_parser("publish", help="write the guide the API serves")
    publish.add_argument("city")
    group = publish.add_mutually_exclusive_group(required=True)
    group.add_argument("--reviewer", help="publish as reviewed by this person (after `review`)")
    group.add_argument(
        "--unreviewed", action="store_true", help="publish a short guide marked as not reviewed"
    )

    reports = sub.add_parser("reports", help="open reader reports on guides")
    reports.add_argument("--city")
    resolve = sub.add_parser("resolve", help="mark a reader report as dealt with")
    resolve.add_argument("report_id")
    return parser


def _cities(args: argparse.Namespace) -> list[CityEntry]:
    if args.all:
        return list(registry().values())
    if not args.city:
        raise pipeline.PipelineError("name a city, or pass --all")
    return [get_city(args.city)]


@contextlib.asynccontextmanager
async def _fetcher(settings: Settings) -> AsyncIterator[ProviderClient]:
    verify: ssl.SSLContext | bool = (
        truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT) if settings.provider_system_certs else True
    )
    async with httpx.AsyncClient(
        timeout=settings.provider_timeout_seconds,
        headers={"User-Agent": settings.provider_user_agent},
        follow_redirects=True,
        verify=verify,
    ) as http:
        yield ProviderClient("wikimedia", http, min_interval=0.4, backoff=1.5)


def _llm(settings: Settings) -> Llm | None:
    if not (settings.llm_enabled and settings.anthropic_api_key):
        return None
    from pathik.adapters.llm_anthropic import AnthropicBackend

    backend = AnthropicBackend(
        settings.anthropic_api_key.get_secret_value(),
        {"fast": settings.model_fast, "planner": settings.model_planner},
        timeout=max(settings.llm_timeout_seconds, 120.0),
    )
    return Llm(backend, max_calls_per_run=100)


def _show_claim(claim: Claim, status: str, out: Out) -> None:
    out(f"\n[{claim.section}] {claim.title}   ({status})")
    out(f"  claim:  {claim.text}")
    for evidence in claim.evidence:
        out(f"  source: {evidence.heading} · {evidence.source_url}")
        out(f"          “{evidence.excerpt}”")
    if not claim.evidence and claim.section not in ("summary", "tips"):
        out("  (no source passage found for this claim)")


def review_city(
    ws: Workspace,
    city_id: str,
    reviewer: str,
    *,
    now: datetime,
    ask: Ask,
    out: Out,
    only_list: bool,
) -> None:
    result = pipeline.check(ws, city_id)
    passages = ws.passages(city_id)
    claims = claims_of(result.guide, passages)
    state = ws.review(city_id)
    pending = [c for c in claims if status_of(c, state) == "pending"]
    out(f"{city_id}: {len(claims)} claims, {len(pending)} waiting for review")
    if only_list:
        for claim in claims:
            _show_claim(claim, status_of(claim, state), out)
            out(f"  key:    {claim.key}")
        return
    for claim in pending:
        _show_claim(claim, "pending", out)
        while True:
            answer = ask("  [a]pprove  [r]eject  [s]kip  [q]uit > ").strip().lower()
            if answer in ("a", "r"):
                decide(state, claim, "approved" if answer == "a" else "rejected", reviewer, now)
                ws.save_review(city_id, state)
                break
            if answer == "s":
                break
            if answer == "q":
                return
    waiting = sum(1 for c in claims if status_of(c, state) == "pending")
    out(f"\n{waiting} claims still waiting." if waiting else "\nEvery claim has been judged.")


def _status(ws: Workspace, published: Path, out: Out) -> None:
    out(f"{'city':<10} {'passages':>8} {'draft':>6} {'judged':>9}  published")
    for city in registry().values():
        passages = ws.passages(city.id)
        draft = ws.draft(city.id)
        judged = "-"
        if draft:
            claims = claims_of(draft, passages)
            state = ws.review(city.id)
            judged = f"{sum(1 for c in claims if status_of(c, state) != 'pending')}/{len(claims)}"
        live = "yes" if (published / f"{city.id}.json").exists() else "-"
        drafted = "yes" if draft else "-"
        out(f"{city.id:<10} {len(passages):>8} {drafted:>6} {judged:>9}  {live}")


async def _reports(settings: Settings, city: str | None, out: Out) -> None:
    database = Database(settings.database_url)
    try:
        async with database.session_factory() as session:
            query = select(GuideReportRow).where(GuideReportRow.resolved_at.is_(None))
            if city:
                query = query.where(GuideReportRow.city_id == city)
            rows = (await session.scalars(query.order_by(GuideReportRow.created_at))).all()
        out(f"{len(rows)} open reports")
        for row in rows:
            out(f"\n{row.id}  {row.city_id}  {row.issue}  {row.item_name}")
            if row.comment:
                out(f"  “{row.comment}”")
    finally:
        await database.dispose()


async def _resolve(settings: Settings, report_id: str, out: Out) -> int:
    database = Database(settings.database_url)
    try:
        async with database.session_factory() as session:
            result = await session.execute(
                update(GuideReportRow)
                .where(GuideReportRow.id == report_id, GuideReportRow.resolved_at.is_(None))
                .values(resolved_at=utcnow())
            )
            await session.commit()
        if result.rowcount == 0:  # type: ignore[attr-defined]
            out(f"no open report {report_id}")
            return 1
        out(f"resolved {report_id}")
        return 0
    finally:
        await database.dispose()


def main(
    argv: list[str] | None = None,
    *,
    settings: Settings | None = None,
    ask: Ask = input,
    out: Out = print,
    now: Callable[[], datetime] = utcnow,
) -> int:
    args = _parser().parse_args(argv)
    settings = settings or get_settings()
    ws = Workspace(args.workspace)
    published = args.published or published_dir()
    try:
        return _run(args, settings, ws, published, ask, out, now)
    except (pipeline.PipelineError, KeyError) as error:
        print(f"error: {error.args[0] if error.args else error}", file=sys.stderr)
        return 1


def _run(
    args: argparse.Namespace,
    settings: Settings,
    ws: Workspace,
    published: Path,
    ask: Ask,
    out: Out,
    now: Callable[[], datetime],
) -> int:
    command: str = args.command
    if command == "status":
        _status(ws, published, out)
    elif command == "ingest":

        async def ingest_all() -> None:
            async with _fetcher(settings) as client:
                for city in _cities(args):
                    refresh = await pipeline.ingest(ws, client, city, settings, now())
                    out(
                        f"{city.id}: {len(ws.passages(city.id))} passages "
                        f"(+{len(refresh.added)} new, {len(refresh.changed)} changed, "
                        f"{len(refresh.removed)} gone)"
                    )

        asyncio.run(ingest_all())
    elif command == "draft":

        async def draft_all() -> None:
            llm = _llm(settings)
            for city in _cities(args):
                result = await pipeline.draft(ws, llm, city, now(), skeleton=args.skeleton)
                out(f"{city.id}: drafted; {len(result.dropped)} items dropped by the checks")
                for dropped in result.dropped:
                    out(f"  - {dropped.section}: {dropped.name}: {dropped.reason}")
                for problem in result.problems:
                    out(f"  ! {problem}")

        asyncio.run(draft_all())
    elif command == "check":
        for city in _cities(args):
            result = pipeline.check(ws, city.id)
            out(f"{city.id}: {len(result.dropped)} items would be dropped")
            for dropped in result.dropped:
                out(f"  - {dropped.section}: {dropped.name}: {dropped.reason}")
            for problem in result.problems:
                out(f"  ! {problem}")
    elif command == "review":
        review_city(ws, args.city, args.reviewer, now=now(), ask=ask, out=out, only_list=args.list)
    elif command == "decide":
        result = pipeline.check(ws, args.city)
        claims = {c.key: c for c in claims_of(result.guide, ws.passages(args.city))}
        if args.key not in claims:
            raise pipeline.PipelineError(f"no claim {args.key!r}; run `review {args.city} --list`")
        state = ws.review(args.city)
        decide(
            state,
            claims[args.key],
            "approved" if args.verdict == "approve" else "rejected",
            args.reviewer,
            now(),
            args.note,
        )
        ws.save_review(args.city, state)
        out(f"{args.verdict}d {args.key}")
    elif command == "publish":
        guide = pipeline.publish(
            ws,
            args.city,
            published,
            now=now(),
            reviewer=args.reviewer,
            unreviewed=args.unreviewed,
        )
        out(f"published {guide.id} as {guide.status} to {published / (guide.id + '.json')}")
    elif command == "unpublish":
        for city in _cities(args):
            taken_down = pipeline.unpublish(city.id, published)
            out(f"{city.id}: {'taken down' if taken_down else 'was not published'}")
    elif command == "reports":
        asyncio.run(_reports(settings, args.city, out))
    elif command == "resolve":
        return asyncio.run(_resolve(settings, args.report_id, out))
    return 0
