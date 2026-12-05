from typing import Annotated

from fastapi import APIRouter, Query, Request, Response

from pathik.adapters.planning_repositories import ArtifactsRepo
from pathik.api.deps import CurrentUser, SessionDep, SettingsDep
from pathik.api.errors import PROBLEM_RESPONSES
from pathik.application.artifact_views import artifact_out, artifact_summary
from pathik.application.dto import ArtifactListOut, ArtifactOut
from pathik.application.ports import Providers
from pathik.application.services.chats import ChatService
from pathik.application.services.edits import ArtifactPatchIn, ArtifactPatchOut, EditService
from pathik.core.errors import not_found

router = APIRouter(responses=PROBLEM_RESPONSES, tags=["artifacts"])


@router.get("/v1/artifacts/{artifact_id}", response_model=ArtifactOut)
async def get_artifact(
    artifact_id: str, response: Response, user: CurrentUser, session: SessionDep
) -> ArtifactOut:
    """A stored plan. Artifacts never change once written, so clients may cache by id."""
    row = await ArtifactsRepo(session).get_for_user(user.id, artifact_id)
    if row is None:
        raise not_found("artifact_not_found")
    response.headers["Cache-Control"] = "private, max-age=31536000, immutable"
    response.headers["ETag"] = f'"{row.id}-{row.version}"'
    return artifact_out(row)


@router.patch("/v1/artifacts/{artifact_id}", response_model=ArtifactPatchOut)
async def patch_artifact(
    artifact_id: str,
    body: ArtifactPatchIn,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> ArtifactPatchOut:
    """Apply manual edits and store the result as a new version. The original is kept."""
    providers: Providers = request.app.state.runs.providers
    return await EditService(session, providers, settings).patch(user.id, artifact_id, body)


@router.get("/v1/chats/{chat_id}/artifacts", response_model=ArtifactListOut)
async def list_artifacts(
    chat_id: str,
    user: CurrentUser,
    session: SessionDep,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    cursor: Annotated[str | None, Query(max_length=300)] = None,
) -> ArtifactListOut:
    chat = await ChatService(session).require(user.id, chat_id)
    rows, next_cursor = await ArtifactsRepo(session).page(chat.id, limit=limit, cursor=cursor)
    return ArtifactListOut(items=[artifact_summary(row) for row in rows], next_cursor=next_cursor)
