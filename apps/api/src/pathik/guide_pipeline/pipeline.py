"""The pipeline's steps, each reading and writing the workspace."""

from datetime import datetime
from pathlib import Path

from pathik.application.llm import Llm
from pathik.core.config import Settings
from pathik.domain.guides import CityGuide, Review, validate_guide
from pathik.guide_pipeline.checks import CheckResult, check_guide
from pathik.guide_pipeline.drafting import draft_with_model, skeleton_guide
from pathik.guide_pipeline.passages import Refresh, diff_passages
from pathik.guide_pipeline.registry import CityEntry
from pathik.guide_pipeline.review import apply_review, claims_of, status_of
from pathik.guide_pipeline.sources import JsonFetcher, ingest_city
from pathik.guide_pipeline.workspace import Workspace


class PipelineError(Exception):
    """A step cannot run, or a guide is not fit to publish. The message says why."""


async def ingest(
    ws: Workspace, client: JsonFetcher, city: CityEntry, settings: Settings, now: datetime
) -> Refresh:
    """Fetch the sources again and say what changed since last time."""
    fresh = await ingest_city(
        client,
        city,
        wikipedia_url=settings.wikipedia_url,
        wikivoyage_url=settings.wikivoyage_url,
        user_agent=settings.provider_user_agent,
        now=now,
    )
    refresh = diff_passages(ws.passages(city.id), fresh)
    ws.save_passages(city.id, fresh)
    ws.save_refresh(city.id, refresh, now)
    return refresh


async def draft(
    ws: Workspace, llm: Llm | None, city: CityEntry, now: datetime, *, skeleton: bool = False
) -> CheckResult:
    passages = ws.passages(city.id)
    if not passages:
        raise PipelineError(f"no source passages for {city.id}: run `ingest {city.id}` first")
    if skeleton:
        guide = skeleton_guide(city, passages, now)
    elif llm is None or not llm.available:
        raise PipelineError(
            "drafting needs the language model: set ANTHROPIC_API_KEY, or pass --skeleton for a "
            "guide with no claims"
        )
    else:
        guide = await draft_with_model(llm, city, passages, now)
    result = check_guide(guide, passages)
    ws.save_draft(city.id, result.guide)
    # A new draft is a new thing to judge: earlier decisions apply only where wording is unchanged.
    return result


def check(ws: Workspace, city_id: str) -> CheckResult:
    guide = ws.draft(city_id)
    if guide is None:
        raise PipelineError(f"no draft for {city_id}: run `draft {city_id}` first")
    return check_guide(guide, ws.passages(city_id))


def publish(
    ws: Workspace,
    city_id: str,
    out_dir: Path,
    *,
    now: datetime,
    reviewer: str | None = None,
    unreviewed: bool = False,
) -> CityGuide:
    """Write the guide the API serves. A reviewed guide needs every claim judged by a person."""
    if bool(reviewer) == unreviewed:
        raise PipelineError("publish with --reviewer NAME (after review) or with --unreviewed")
    guide = ws.draft(city_id)
    if guide is None:
        raise PipelineError(f"no draft for {city_id}: run `draft {city_id}` first")
    passages = ws.passages(city_id)
    result = check_guide(guide, passages)
    if result.problems:
        raise PipelineError("the draft has problems: " + "; ".join(result.problems))

    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    if unreviewed:
        final = result.guide.model_copy(
            update={"status": "limited", "review": Review(), "tips": []}
        )
    else:
        refresh = ws.refresh(city_id)
        if refresh and refresh.any and refresh.at and refresh.at > (guide.generated_at or ""):
            raise PipelineError(
                "the sources changed after this draft was made: run `draft` again and re-review"
            )
        claims = claims_of(result.guide, passages)
        waiting = [c.key for c in claims if status_of(c, ws.review(city_id)) == "pending"]
        if waiting:
            raise PipelineError(
                f"{len(waiting)} claims are still waiting for review: {waiting[:3]}…"
            )
        state = ws.review(city_id)
        if status_of(claims[0], state) != "approved":  # the summary is always the first claim
            raise PipelineError("the summary was not approved")
        reviewed = apply_review(result.guide, claims, state)
        final = reviewed.model_copy(
            update={
                "status": "ready",
                "review": Review(reviewed=True, reviewer=reviewer, reviewed_at=stamp),
            }
        )
    final = validate_guide(final)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"{city_id}.json").write_text(
        final.model_dump_json(indent=2) + "\n", encoding="utf-8"
    )
    return final


def unpublish(city_id: str, out_dir: Path) -> bool:
    """Take a guide down at once; the prototype guide, if there is one, is served again."""
    path = out_dir / f"{city_id}.json"
    if not path.exists():
        return False
    path.unlink()
    return True
