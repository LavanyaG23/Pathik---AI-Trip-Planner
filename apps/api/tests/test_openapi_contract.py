from pathik.api.openapi import SPEC_PATH, render


def test_checked_in_openapi_matches_the_application() -> None:
    assert SPEC_PATH.read_text(encoding="utf-8") == render(), (
        "apps/api/openapi.json is stale. Run `python -m pathik.api.openapi` and then "
        "`npm run gen:api` in apps/web."
    )
