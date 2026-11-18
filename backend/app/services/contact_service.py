"""상대의 설정·이름 저장 — 저장한 뒤 그래프의 말투 층을 맞춘다 (`services/style_sync.py`).

저장 자체는 저장소가 한다(버전 충돌·소유권 검사 포함). 이 서비스는 "저장이 끝나면 그 상대의 층을 다시
만든다"만 더한다 — 층의 목표는 저장된 설정이고, 호칭 관찰은 상대 이름(이름+아/야)에 기대기 때문이다.
다시 만들기는 뒤에서 돈다: 저장 응답이 Neo4j를 기다리지 않고, 실패해도 저장은 성공이다.
"""

from __future__ import annotations

from uuid import UUID

from app.domain.contact import Contact
from app.domain.persona import PersonaSettings, PersonaVersion, RelationshipType
from app.repositories.base import ContactRepo
from app.services.style_sync import StyleLayerSync


class ContactService:
    def __init__(self, contacts: ContactRepo, style_sync: StyleLayerSync | None = None) -> None:
        self._contacts = contacts
        self._style_sync = style_sync

    async def save_persona(
        self, user_id: str, contact_id: UUID, settings: PersonaSettings, expected_version: int | None
    ) -> PersonaVersion:
        saved = await self._contacts.save_persona(user_id, contact_id, settings, expected_version)
        self._sync(user_id, contact_id)
        return saved

    async def update(
        self,
        user_id: str,
        contact_id: UUID,
        *,
        alias: str | None = None,
        relationship_type: RelationshipType | None = None,
    ) -> Contact:
        contact = await self._contacts.update(
            user_id, contact_id, alias=alias, relationship_type=relationship_type
        )
        self._sync(user_id, contact.id)
        return contact

    def _sync(self, user_id: str, contact_id: UUID) -> None:
        if self._style_sync is not None:
            self._style_sync.schedule(user_id, contact_id)
