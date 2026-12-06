from pathik.adapters.providers.sacred_sites import (
    _overpass_query,
    _overpass_region_query,
    _wikidata_query,
    _wikidata_region_query,
    parse_overpass,
    parse_wikidata,
)
from pathik.domain.geo import LatLon
from pathik.domain.itinerary import StopType
from pathik.domain.place_rules import classify_place


def test_overpass_results_include_source_and_wikidata_provenance() -> None:
    places = parse_overpass(
        {
            "elements": [
                {
                    "type": "way",
                    "id": 1234,
                    "center": {"lat": 25.31, "lon": 83.01},
                    "tags": {
                        "name": "Kashi Vishwanath Jyotirlinga",
                        "amenity": "place_of_worship",
                        "religion": "hindu",
                        "wikidata": "Q123456",
                    },
                },
                {"type": "node", "id": 9, "tags": {"amenity": "place_of_worship"}},
            ]
        }
    )

    assert len(places) == 1
    assert places[0].kind == StopType.TEMPLE
    assert places[0].source_key == "osm:way/1234"
    assert places[0].wikidata_id == "Q123456"
    assert places[0].stop_id == "place-osm-way-1234"
    assert places[0].description.startswith("Jyotirlinga")


def test_wikidata_results_parse_coordinates_and_sacred_classification() -> None:
    places = parse_wikidata(
        {
            "results": {
                "bindings": [
                    {
                        "site": {"value": "http://www.wikidata.org/entity/Q654321"},
                        "siteLabel": {"value": "Kashi Vishwanath Temple"},
                        "siteDescription": {"value": "One of the twelve Jyotirlingas"},
                        "coordinate": {"value": "Point(83.0109 25.3109)"},
                        "religion": {"value": "http://www.wikidata.org/entity/Q9089"},
                    }
                ]
            }
        }
    )

    assert len(places) == 1
    assert places[0].lat == 25.3109 and places[0].lon == 83.0109
    assert places[0].source_key == "wikidata:Q654321"
    assert places[0].description.startswith("Jyotirlinga")


def test_overpass_query_is_scoped_to_the_requested_location_and_radius() -> None:
    query = _overpass_query(LatLon(25.3176, 82.9739), 25000)

    assert "around:25000,25.31760,82.97390" in query
    assert "Jyotirlinga" in query or "jyotirlinga" in query
    assert "dham" in query


def test_wikidata_query_keeps_sparql_braces_and_fills_parameters() -> None:
    query = _wikidata_query(LatLon(25.3176, 82.9739), 25000)

    assert "Point(82.97390 25.31760)" in query
    assert 'wikibase:radius "25"' in query
    assert "wd:Q5766476" in query
    assert "wd:Q9089" in query and "wdt:P140" in query
    assert "{lon}" not in query and "{lat}" not in query and "{radius_km}" not in query


def test_region_queries_search_inside_the_named_administrative_area() -> None:
    overpass = _overpass_region_query('Rajasthan" }')
    wikidata = _wikidata_region_query('Rajasthan" }')

    assert 'area["name"="Rajasthan\\" }"]' in overpass
    assert 'rdfs:label "Rajasthan\\" }"@en' in wikidata
    assert "wd:Q842402" in wikidata
    assert "wd:Q5766476" in wikidata
    assert "wd:Q9089" in wikidata


def test_overpass_results_require_hindu_affiliation() -> None:
    places = parse_overpass(
        {
            "elements": [
                {
                    "type": "node",
                    "id": 1,
                    "lat": 25.31,
                    "lon": 83.01,
                    "tags": {"name": "Kashi Vishwanath Temple", "religion": "hindu"},
                },
                {
                    "type": "node",
                    "id": 2,
                    "lat": 25.32,
                    "lon": 83.02,
                    "tags": {"name": "Shiva Temple", "religion": "buddhist"},
                },
                {
                    "type": "node",
                    "id": 3,
                    "lat": 25.33,
                    "lon": 83.03,
                    "tags": {"name": "Old Temple"},
                },
            ]
        }
    )

    assert [place.title for place in places] == ["Kashi Vishwanath Temple"]


def test_wikidata_results_require_explicit_hindu_affiliation() -> None:
    data = {
        "results": {
            "bindings": [
                {
                    "site": {"value": "http://www.wikidata.org/entity/Q1"},
                    "siteLabel": {"value": "Hindu Temple"},
                    "coordinate": {"value": "Point(83.0109 25.3109)"},
                    "religion": {"value": "http://www.wikidata.org/entity/Q9089"},
                },
                {
                    "site": {"value": "http://www.wikidata.org/entity/Q2"},
                    "siteLabel": {"value": "Buddhist Temple"},
                    "coordinate": {"value": "Point(83.0109 25.3109)"},
                    "religion": {"value": "http://www.wikidata.org/entity/Q748"},
                },
                {
                    "site": {"value": "http://www.wikidata.org/entity/Q3"},
                    "siteLabel": {"value": "Unverified Temple"},
                    "coordinate": {"value": "Point(83.0109 25.3109)"},
                },
            ]
        }
    }

    assert [place.title for place in parse_wikidata(data)] == ["Hindu Temple"]


def test_wikipedia_temple_results_require_hindu_affiliation() -> None:
    assert classify_place("Kashi Vishwanath Temple", "Hindu temple") is not None
    assert classify_place("Buddhist Temple", "Buddhist temple") is None
    assert classify_place("Golden Temple", "Sikh gurdwara") is None
    assert classify_place("Old Temple", "Temple in India") is None
    assert classify_place("Historic Sikh Fort", "Fortress from the Sikh Empire") is not None
