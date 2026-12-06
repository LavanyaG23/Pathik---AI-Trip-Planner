import httpx
from pathik.adapters.providers.http import ProviderClient
from pathik.adapters.providers.nominatim import NominatimGeocoder, _place


def test_nominatim_search_result_preserves_its_administrative_region() -> None:
    place = _place(
        {
            "lat": "27.36",
            "lon": "75.40",
            "name": "Khatu Shyam",
            "display_name": "Khatu Shyam, Rajasthan, India",
            "osm_type": "node",
            "osm_id": 123,
            "address": {"state": "Rajasthan"},
        }
    )

    assert place.region == "Rajasthan"


async def test_geocoder_requests_region_details_for_search_results() -> None:
    requests: list[httpx.Request] = []

    def respond(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            200,
            json=[
                {
                    "lat": "27.36",
                    "lon": "75.40",
                    "name": "Khatu Shyam",
                    "display_name": "Khatu Shyam, Rajasthan, India",
                    "osm_type": "node",
                    "osm_id": 123,
                    "address": {"state": "Rajasthan"},
                }
            ],
        )

    async def no_wait(_seconds: float) -> None:
        return None

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as http:
        provider = ProviderClient("test", http, sleep=no_wait)
        place = await NominatimGeocoder(provider, "https://nominatim.test").geocode("Khatu Shyam")

    assert place is not None
    assert place.region == "Rajasthan"
    assert requests[0].url.params.get("addressdetails") == "1"
