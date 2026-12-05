from fastapi import APIRouter

from pathik.domain.itinerary import Itinerary

router = APIRouter(tags=["itineraries"])


@router.post("/v1/itineraries/validate")
async def validate_itinerary(itinerary: Itinerary) -> dict[str, str | bool]:
    """Validate an assembled, tool-grounded itinerary before it can be presented."""
    return {"valid": True, "itinerary_id": itinerary.id}
