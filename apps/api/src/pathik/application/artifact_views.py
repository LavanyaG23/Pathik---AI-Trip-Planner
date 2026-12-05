"""How stored artifacts are presented. Kept separate so services can share it without cycles."""

from typing import Any

from pathik.adapters.db.models import ArtifactRow
from pathik.application.dto import ArtifactOut, ArtifactSummary


def artifact_summary(row: ArtifactRow) -> ArtifactSummary:
    itinerary: dict[str, Any] = row.itinerary
    extras: dict[str, Any] = row.extras
    days = itinerary.get("days", [])
    return ArtifactSummary(
        id=row.id,
        kind="options" if row.kind == "options" else "trip",
        title=row.title,
        version=row.version,
        mode=extras.get("mode"),
        days=len(days),
        stops=sum(len(day.get("stops", [])) for day in days),
        total_inr=float(extras.get("total_inr", 0)),
        budget_inr=itinerary.get("budget_inr"),
        created_at=row.created_at,
    )


def artifact_out(row: ArtifactRow) -> ArtifactOut:
    return ArtifactOut(
        id=row.id,
        chat_id=row.chat_id,
        kind="options" if row.kind == "options" else "trip",
        version=row.version,
        parent_id=row.parent_id,
        title=row.title,
        requirements=row.requirements,
        itinerary=row.itinerary,
        validation=row.validation,
        extras=row.extras,
        provenance=row.provenance,
        created_at=row.created_at,
    )
