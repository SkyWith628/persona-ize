"""말투 층 투영기 — 한 상대의 설정(목표)과 메시지(관찰)를 읽어 그래프의 말투 층을 통째로 다시 만든다.

`graph/style_layer.py`가 층의 모양을, 이 파일이 "어디서 읽어 어떻게 쓰는가"를 맡는다.

읽는 것 (전부 PostgreSQL, 모델 호출 없음)
- 목표: `ContactRepo.latest_persona` — 저장된 설정의 최신 버전. 없으면 목표 없는 층이 된다.
- 관찰: `ai.register_source.own_messages` → `recent_before`(최근 500건) → `ai.register.build_profile`,
  `ai.voice.voice_traits`. 제안 카드(`services/suggestion_service.py`)·그래프 화면
  (`services/register_view.py`)과 **같은 입력·같은 상한**이다 — 같은 상대에 대해 다른 구간이 나오지 않게.
- 계기: 말투가 바뀐 확정 구간(`ai.register.changed_segment`)이 있을 때만 `graph.trigger.find_trigger`.
  사건 그래프에 상대 노드가 없으면(아직 수집 전) 계기 없이 만든다.

쓰는 것
- `GraphStore.replace_style_layer` 한 번. 목표도 관찰도 없으면 쓰지 않고 있던 층을 지운다.
- 같은 상대의 다시 만들기는 한 번에 하나씩이다(프로세스 안 잠금). 겹치면 서로의 층을 지울 수 있다.

언제 부르는가
- 이 파일은 정하지 않는다. `services/style_sync.py`(`StyleLayerSync`)가 가져오기·그래프 수집·대화 삭제·
  화자 고치기·설정 저장·상대 삭제에 맞춰 부르고, 실패하면 낡은 층을 남기지 않고 지운다. 직접 부르면
  부른 시점의 사본일 뿐이다 — 운영자가 전부 다시 만들 때는 `scripts/style_layer.py`.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
from uuid import UUID

from app.ai.register import build_profile, changed_segment
from app.ai.register_source import own_messages, recent_before
from app.ai.voice import voice_traits
from app.domain.conversation import exception_kind
from app.graph.store import GraphStore
from app.graph.style_layer import StyleLayer, StyleTrigger, assemble_style_layer
from app.graph.trigger import find_trigger
from app.repositories.base import ContactRepo, ConversationRepo
from app.services.locks import KeyedLocks

log = logging.getLogger(__name__)


class StyleLayerProjector:
    def __init__(self, store: GraphStore, contacts: ContactRepo, conversations: ConversationRepo) -> None:
        self._store = store
        self._contacts = contacts
        self._conversations = conversations
        self._locks = KeyedLocks()  # ("style", user_id, contact_id) → 다시 만들기 잠금

    async def build(self, user_id: str, contact_id: UUID, *, now: datetime | None = None) -> StyleLayer:
        """지금의 설정과 메시지로 층을 계산만 한다 (그래프에 쓰지 않는다). 상대가 없으면 NotFoundError."""
        contact = await self._contacts.get(user_id, contact_id)
        persona = await self._contacts.latest_persona(user_id, contact_id)
        everything = await own_messages(self._conversations, user_id, contact_id)
        mine = recent_before(everything, None)

        profile = voice = None
        if mine:
            # 메시지 수백 건에 정규식을 여러 번 돌린다 — 이벤트 루프 밖에서 계산한다
            profile = await asyncio.to_thread(build_profile, mine, contact.alias)
            voice = await asyncio.to_thread(voice_traits, [text for _, _, text in mine])

        entity_uuid, trigger, changed = None, None, None
        try:
            entity_uuid = await self._store.find_entity_uuid(user_id, contact.name_in_graph)
        except Exception as exc:  # noqa: BLE001 - 사건 그래프와의 연결은 부가 정보다
            log.warning("style layer: entity lookup failed, building without it: %s", exception_kind(exc))
        if profile is not None and entity_uuid is not None:
            changed = changed_segment(profile)
            if changed is not None:
                found, _hints = await find_trigger(self._store, user_id, entity_uuid, changed.start)
                if found is not None and found.event_uuid:
                    trigger = StyleTrigger(event_uuid=found.event_uuid, event=found.event, at=found.at)

        return assemble_style_layer(
            contact,
            persona,
            profile,
            voice,
            built_at=now or datetime.now(UTC),
            entity_uuid=entity_uuid,
            trigger=trigger,
            changed=changed,
            # 상한을 적용하기 전의 수다. 읽는 쪽(첨삭 경로)이 지금의 내 메시지 수와 견주어 낡음을 알아챈다
            source_messages=len(everything),
        )

    async def rebuild(
        self, user_id: str, contact_id: UUID, *, now: datetime | None = None
    ) -> StyleLayer | None:
        """층을 계산해 그래프에 통째로 다시 쓴다. 쓴 층을 돌려준다.

        목표도 관찰도 없으면 있던 층을 지우고 None. 그래프 쓰기가 실패하면 예외를 그대로 올린다 —
        옛 층이 남는다(`GraphitiStore.replace_style_layer`의 순서 참고).
        """
        async with self._locks.hold(("style", user_id, str(contact_id))):
            layer = await self.build(user_id, contact_id, now=now)
            if layer.empty:
                await self._store.remove_style_layer(user_id, layer.contact_id)
                return None
            await self._store.replace_style_layer(user_id, layer)
            return layer

    async def remove(self, user_id: str, contact_id: UUID) -> int:
        """한 상대의 층을 지운다. 지운 노드 수."""
        async with self._locks.hold(("style", user_id, str(contact_id))):
            return await self._store.remove_style_layer(user_id, str(contact_id))
