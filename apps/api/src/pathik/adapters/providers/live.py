import ssl

import httpx
import truststore

from pathik.adapters.providers.http import ProviderClient
from pathik.adapters.providers.nominatim import NominatimGeocoder, NominatimHotels
from pathik.adapters.providers.osrm import OsrmRouter
from pathik.adapters.providers.sacred_sites import SacredSites
from pathik.adapters.providers.wikipedia import WikipediaPlaces
from pathik.core.config import Settings


class LiveProviders:
    """The public geo services, sharing one HTTP client and one limiter per service."""

    def __init__(self, settings: Settings) -> None:
        verify: ssl.SSLContext | bool = (
            truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            if settings.provider_system_certs
            else True
        )
        self._http = httpx.AsyncClient(
            timeout=settings.provider_timeout_seconds,
            headers={"User-Agent": settings.provider_user_agent},
            follow_redirects=True,
            verify=verify,
        )
        # Nominatim's policy: at most one request per second, and Wikimedia asks for politeness.
        nominatim = ProviderClient("nominatim", self._http, min_interval=1.1)
        osrm = ProviderClient("osrm", self._http, min_interval=0.1)
        wikipedia = ProviderClient("wikipedia", self._http, min_interval=0.15, backoff=1.5)
        overpass = ProviderClient("overpass", self._http, min_interval=1.1, backoff=2.0)
        wikidata = ProviderClient("wikidata", self._http, min_interval=1.0, backoff=2.0)
        self.geocoder = NominatimGeocoder(nominatim, settings.nominatim_url)
        self.hotels = NominatimHotels(nominatim, settings.nominatim_url)
        self.router = OsrmRouter(osrm, settings.osrm_url)
        self.places = WikipediaPlaces(
            wikipedia, settings.wikipedia_url, settings.provider_user_agent
        )
        self.sacred_sites = SacredSites(
            overpass,
            wikidata,
            settings.overpass_url,
            settings.wikidata_sparql_url,
        )

    async def aclose(self) -> None:
        await self._http.aclose()
