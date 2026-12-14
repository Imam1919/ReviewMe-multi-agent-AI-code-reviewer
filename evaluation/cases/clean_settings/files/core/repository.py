import asyncio
import logging

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .models import Note
from .settings import Settings

log = logging.getLogger(__name__)


class NotesRepository:
    def __init__(self, session: AsyncSession, settings: Settings):
        self.session = session
        self.settings = settings

    async def list_for_owner(self, owner_id: int, page: int = 0) -> list[Note]:
        query = (
            select(Note)
            .where(Note.owner_id == owner_id)
            .order_by(Note.created_at.desc())
            .limit(self.settings.page_size)
            .offset(page * self.settings.page_size)
        )
        return list((await self.session.scalars(query)).all())

    async def delete(self, owner_id: int, note_id: int) -> bool:
        note = await self.session.get(Note, note_id)
        if note is None or note.owner_id != owner_id:
            return False
        await self.session.delete(note)
        await self.session.commit()
        return True

    async def sync_to_api(self, notes: list[Note]) -> int:
        synced = 0
        async with httpx.AsyncClient(
            base_url=self.settings.api_base_url, timeout=self.settings.request_timeout
        ) as client:
            for note in notes:
                try:
                    response = await client.put(f"/notes/{note.id}", json={"text": note.text})
                    response.raise_for_status()
                    synced += 1
                except asyncio.CancelledError:
                    log.info("Sync cancelled after %d notes", synced)
                    raise
                except httpx.HTTPError as e:
                    log.warning("Could not sync note %s: %s", note.id, e)
        return synced
