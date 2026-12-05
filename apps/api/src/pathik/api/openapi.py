"""Export the OpenAPI document that the web client's TypeScript types are generated from.

Run ``python -m pathik.api.openapi`` to rewrite ``apps/api/openapi.json``. A test fails when the
checked-in file no longer matches the application, so the contract cannot drift silently.
"""

import json
from pathlib import Path

from pathik.api.main import create_app
from pathik.core.config import Settings

SPEC_PATH = Path(__file__).resolve().parents[3] / "openapi.json"


def render() -> str:
    app = create_app(Settings(environment="test", database_url="sqlite+aiosqlite:///:memory:"))
    return json.dumps(app.openapi(), indent=2, ensure_ascii=False) + "\n"


def main() -> None:
    SPEC_PATH.write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {SPEC_PATH}")


if __name__ == "__main__":
    main()
