"""Where the pipeline keeps its files: one folder per city, plain JSON, easy to read and to diff."""

import json
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, Field

from pathik.domain.guides import CityGuide
from pathik.guide_pipeline.passages import Passage, Refresh


class Decision(BaseModel):
    status: str  # approved | rejected
    # Hash of the claim when it was judged: if the draft is edited afterwards, the decision lapses.
    claim_hash: str
    reviewer: str
    decided_at: str
    note: str | None = None


class ReviewState(BaseModel):
    decisions: dict[str, Decision] = Field(default_factory=dict)


class Workspace:
    def __init__(self, root: Path) -> None:
        self.root = root

    def folder(self, city_id: str) -> Path:
        path = self.root / city_id
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _read(self, city_id: str, name: str) -> str | None:
        path = self.root / city_id / name
        return path.read_text(encoding="utf-8") if path.exists() else None

    def _write(self, city_id: str, name: str, text: str) -> None:
        (self.folder(city_id) / name).write_text(text + "\n", encoding="utf-8")

    def passages(self, city_id: str) -> list[Passage]:
        raw = self._read(city_id, "passages.json")
        if raw is None:
            return []
        return [Passage.model_validate(p) for p in json.loads(raw)]

    def save_passages(self, city_id: str, passages: list[Passage]) -> None:
        self._write(
            city_id,
            "passages.json",
            json.dumps([p.model_dump() for p in passages], indent=2, ensure_ascii=False),
        )

    def draft(self, city_id: str) -> CityGuide | None:
        raw = self._read(city_id, "draft.json")
        return CityGuide.model_validate_json(raw) if raw else None

    def save_draft(self, city_id: str, guide: CityGuide) -> None:
        self._write(city_id, "draft.json", guide.model_dump_json(indent=2))

    def review(self, city_id: str) -> ReviewState:
        raw = self._read(city_id, "review.json")
        return ReviewState.model_validate_json(raw) if raw else ReviewState()

    def save_review(self, city_id: str, state: ReviewState) -> None:
        self._write(city_id, "review.json", state.model_dump_json(indent=2))

    def refresh(self, city_id: str) -> Refresh | None:
        raw = self._read(city_id, "refresh.json")
        return Refresh.model_validate_json(raw) if raw else None

    def save_refresh(self, city_id: str, refresh: Refresh, at: datetime) -> None:
        stamped = refresh.model_copy(update={"at": at.strftime("%Y-%m-%dT%H:%M:%SZ")})
        self._write(city_id, "refresh.json", stamped.model_dump_json(indent=2))

    def cities(self) -> list[str]:
        if not self.root.is_dir():
            return []
        return sorted(p.name for p in self.root.iterdir() if p.is_dir())
