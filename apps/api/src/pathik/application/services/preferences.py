from sqlalchemy.ext.asyncio import AsyncSession

from pathik.adapters.db.models import PreferencesRow
from pathik.adapters.planning_repositories import PreferencesRepo
from pathik.application.dto import PreferencesModel
from pathik.core.ids import utcnow


async def load_preferences(session: AsyncSession, user_id: str) -> PreferencesModel:
    """The user's saved defaults, or the built-in defaults when nothing is saved."""
    row = await PreferencesRepo(session).get(user_id)
    return PreferencesModel.model_validate(row.data) if row else PreferencesModel()


async def save_preferences(
    session: AsyncSession, user_id: str, prefs: PreferencesModel
) -> PreferencesModel:
    repo = PreferencesRepo(session)
    row = await repo.get(user_id)
    data = prefs.model_dump(mode="json")
    if row is None:
        repo.add(PreferencesRow(user_id=user_id, data=data, updated_at=utcnow()))
    else:
        row.data = data
        row.updated_at = utcnow()
    await session.commit()
    return prefs
