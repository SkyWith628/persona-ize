"""상대 주변 그래프 조회의 "목표 대 관찰" (`GET /v1/contacts/{id}/graph`의 `style`, knowledge-graph 11절).

말투 층(`graph/style_layer.py`)의 모양 그대로다: 목표(저장된 설정의 축·호칭·버전), 관찰(말투·호칭 구간과
계기 사건, 말버릇), 둘의 차이.

저장된 층을 읽지 않고 요청 때 계산한다
- Neo4j의 층(`GraphStore.read_style_layer`)은 원본(PostgreSQL)의 사본이고 동기화를 놓치면 낡는다. 설정
  저장은 층을 **뒤에서** 다시 만들므로(`StyleLayerSync.schedule`), 저장 직후의 조회는 옛 목표를 읽는다.
- 같은 응답의 `register`는 읽을 때 계산한다. 낡은 층을 그 옆에 놓으면 한 응답이 서로 다른 구간을 말한다.
- 그래서 `register`가 쓰는 **바로 그 관찰**(`services/register_view.RegisterObservation` — 한 요청에서 한 번
  읽은 메시지·프로필·계기)에 지금의 설정을 얹어 `assemble_style_layer`로 묶는다. 층을 쓰는 쪽
  (`graph/style_projector.py`의 `build`)과 같은 조립 함수·같은 입력이므로, 동기화가 맞아 있으면 저장된 층과
  내용이 같다(`tests/test_contact_graph_style.py`가 `build`의 결과와 견준다).
- 치르는 값: 저장된 층이 낡았는지는 이 화면에서 보이지 않고, 견주어 알려 주는 도구도 없다
  (`scripts/style_layer.py`로 다시 만들면 맞는다). `built_at`은 층을 쓴 시각이 아니라 이 응답을 계산한
  시각이다. 투영기는 uuid 없는 계기를 층에 잇지 못해 빼지만, 여기서는 `register`와 맞추려고 그대로 싣는다.

지키는 것: 모델을 부르지 않는다. 아무것도 쓰지 않는다. 대화 본문·설정의 자유 입력은 싣지 않는다(층과
같다). 목표도 관찰도 없으면 None.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

from app.ai.register_gap import Gap
from app.ai.voice import voice_traits
from app.domain.contact import Contact
from app.domain.conversation import local_time
from app.graph.style_layer import (
    StyleLayer,
    StyleRegister,
    StyleTarget,
    StyleTrigger,
    StyleVoice,
    assemble_style_layer,
)
from app.graph.trigger import Trigger
from app.services.register_view import (
    MAX_SEGMENT_MESSAGE_IDS,
    RegisterObservation,
    RegisterTriggerView,
    trigger_view,
)

if TYPE_CHECKING:
    from app.api.deps import AppState


@dataclass(frozen=True)
class StyleSegmentView:
    """관찰 구간 하나. 말투면 `value`가 hapsyo / haeyo / hae, 호칭이면 호칭 문자열."""

    value: str
    start: date  # 한국 시간
    end: date | None  # 다음 구간이 시작한 날. 이어지는 구간이면 None
    count: int
    status: str  # confirmed / candidate / previous
    message_ids: tuple[str, ...]  # 근거 메시지 일부 (그 구간의 최근 것부터 `MAX_SEGMENT_MESSAGE_IDS`개)
    trigger: RegisterTriggerView | None = None  # 말투가 바뀐 확정된 현재 구간에만


@dataclass(frozen=True)
class StyleView:
    target: StyleTarget | None  # 목표. 저장된 설정이 없으면 None
    speech: tuple[StyleSegmentView, ...]  # 관찰: 말투 구간, 시간 순
    address: tuple[StyleSegmentView, ...]  # 관찰: 호칭 구간, 시간 순 (끝에 한 번 나온 후보가 올 수 있다)
    voice: StyleVoice | None  # 관찰: 말버릇
    gaps: tuple[Gap, ...]  # 목표와 관찰의 차이 (호칭 → 말투 순)
    based_on_messages: int  # 관찰에 쓴 내 메시지 수
    built_at: datetime  # 이 값을 계산한 시각 (UTC)


def _day(moment: datetime) -> date:
    return local_time(moment).date()


def _segment_view(reg: StyleRegister) -> StyleSegmentView:
    found = reg.trigger
    return StyleSegmentView(
        value=reg.value,
        start=_day(reg.start),
        end=_day(reg.end) if reg.end is not None else None,
        count=reg.count,
        status=reg.status,
        message_ids=tuple(reg.message_ids[-MAX_SEGMENT_MESSAGE_IDS:]),
        # `register`와 같은 함수로 바꾼다 — 같은 계기가 두 곳에서 다른 날짜로 나가지 않게
        trigger=trigger_view(Trigger(found.event, found.at, ())) if found is not None else None,
    )


def style_layer_view(layer: StyleLayer) -> StyleView:
    """층 → 화면용. 날짜는 한국 시간, 근거 메시지는 구간마다 몇 개만. 순수 함수."""
    return StyleView(
        target=layer.target,
        speech=tuple(_segment_view(r) for r in layer.speech),
        address=tuple(_segment_view(r) for r in layer.address),
        voice=layer.voice,
        gaps=layer.gaps,
        based_on_messages=layer.based_on_messages,
        built_at=layer.built_at,
    )


async def style_view(
    state: AppState,
    user_id: str,
    contact: Contact,
    center: str | None,
    seen: RegisterObservation | None,
    *,
    now: datetime | None = None,
) -> StyleView | None:
    """이 상대의 목표 대 관찰. 목표도 관찰도 없으면 None.

    `seen`은 같은 요청의 `register`가 쓰는 관찰이다(내 메시지가 없으면 None). `center`는 사건 그래프의 상대
    노드. 설정 읽기·말버릇 계산의 예외는 그대로 올린다: 호출 쪽이 잡아 `style` 없이 응답한다.
    """
    persona = await state.contacts.latest_persona(user_id, contact.id)
    profile = voice = trigger = changed = None
    if seen is not None:
        profile, changed = seen.profile, seen.changed
        voice = await asyncio.to_thread(voice_traits, [text for _, _, text in seen.mine])
        if seen.trigger is not None:
            found = seen.trigger
            trigger = StyleTrigger(event_uuid=found.event_uuid, event=found.event, at=found.at)
    layer = assemble_style_layer(
        contact,
        persona,
        profile,
        voice,
        built_at=now or datetime.now(UTC),
        entity_uuid=center,
        trigger=trigger,
        changed=changed,
    )
    return None if layer.empty else style_layer_view(layer)
