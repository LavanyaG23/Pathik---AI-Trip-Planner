from typing import Any

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel

from pathik.adapters.db.models import GuideReportRow
from pathik.adapters.planning_repositories import ArtifactsRepo
from pathik.api.deps import CurrentUser, SessionDep, SettingsDep
from pathik.api.errors import PROBLEM_RESPONSES
from pathik.api.ratelimit import enforce
from pathik.application.dto import GuideFeedbackIn
from pathik.application.ratelimit import Policy
from pathik.application.services.chats import ChatService
from pathik.core.errors import not_found
from pathik.core.ids import new_id, utcnow
from pathik.domain.guides import CityGuide, all_guides, find_guide

router = APIRouter(responses=PROBLEM_RESPONSES, tags=["guides"])


class CitySummary(BaseModel):
    id: str
    name: str
    status: str
    reviewed: bool


class CityListOut(BaseModel):
    items: list[CitySummary]


class ChatGuideOut(BaseModel):
    city_id: str
    name: str
    guide: CityGuide


class ChatGuidesOut(BaseModel):
    items: list[ChatGuideOut]


@router.get("/v1/cities", response_model=CityListOut)
async def list_cities(_user: CurrentUser) -> CityListOut:
    return CityListOut(
        items=[
            CitySummary(id=g.id, name=g.city, status=g.status, reviewed=g.review.reviewed)
            for g in all_guides().values()
        ]
    )


@router.get("/v1/cities/{city_id}/guide", response_model=CityGuide)
async def get_guide(city_id: str, _user: CurrentUser) -> CityGuide:
    """The guide for a city. Every item cites a source; ``status`` says whether it was reviewed."""
    guide = all_guides().get(city_id)
    if guide is None:
        raise not_found("city_not_found")
    return guide


@router.post("/v1/cities/{city_id}/guide/feedback", status_code=204)
async def report_guide_item(
    city_id: str,
    body: GuideFeedbackIn,
    request: Request,
    user: CurrentUser,
    session: SessionDep,
    settings: SettingsDep,
) -> Response:
    """Tell the reviewers that an item is wrong, closed, offensive or out of date."""
    if city_id not in all_guides():
        raise not_found("city_not_found")
    await enforce(
        request,
        Policy("guide-reports", settings.rate_limit_guide_reports_per_day, 86400),
        user.id,
        "guide reports",
    )
    session.add(
        GuideReportRow(
            id=new_id("rep"),
            city_id=city_id,
            item_name=body.item_name,
            issue=body.issue,
            comment=body.comment or None,
            citation_id=body.citation_id,
            user_id=user.id,
            created_at=utcnow(),
        )
    )
    await session.commit()
    return Response(status_code=204)


@router.get("/v1/chats/{chat_id}/guides", response_model=ChatGuidesOut)
async def chat_guides(chat_id: str, user: CurrentUser, session: SessionDep) -> ChatGuidesOut:
    """Guides for the cities of the chat's active trip, in route order."""
    chat = await ChatService(session).require(user.id, chat_id)
    found: dict[str, CityGuide] = {}
    if chat.active_artifact_id:
        row = await ArtifactsRepo(session).get_in_chat(chat.id, chat.active_artifact_id)
        waypoints: list[Any] = (row.requirements.get("waypoints") if row else None) or []
        for place in waypoints:
            guide = find_guide(str(place))
            if guide:
                found.setdefault(guide.id, guide)
    return ChatGuidesOut(
        items=[ChatGuideOut(city_id=g.id, name=g.city, guide=g) for g in found.values()]
    )
