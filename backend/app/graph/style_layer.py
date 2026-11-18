"""그래프의 말투 층 — 상대마다 "어떻게 말하려 하는가(목표)"와 "실제로 어떻게 말해 왔는가(관찰)".

사건 그래프(Graphiti가 메시지에서 추출한 `Entity`·`RELATES_TO`)는 "누구와 무슨 일이 있었나"를 담는다.
말투 층은 그 위에 얹는, **코드가 규칙으로 쓰는** 부분이다. 모델을 부르지 않으므로 같은 입력이면 늘 같은
층이 나오고 비용이 없다.

    (:StyleContact {contact_id, name})                    상대 한 명 (사용자 그래프 안에서)
       ├─[:HAS_TARGET]──▶ (:StyleTarget)                  목표: 사용자가 저장한 설정의 최신 버전
       ├─[:HAS_REGISTER]▶ (:StyleRegister {kind: speech})  관찰: 말투 구간 (반말 → 합쇼체 …), 시간 순
       │                       └─[:TRIGGERED_BY]▶ (:Event) 그 구간이 시작된 계기 (사건 그래프의 노드)
       ├─[:HAS_REGISTER]▶ (:StyleRegister {kind: address}) 관찰: 호칭 구간
       ├─[:HAS_VOICE]───▶ (:StyleVoice)                    관찰: 말버릇 (문장 끝·웃음 표시 …)
       ├─[:HAS_GAP]─────▶ (:StyleGap)                      목표와 관찰이 어긋난 점
       └─[:SAME_AS]─────▶ (:Entity:Person)                 사건 그래프의 같은 사람

원본이 아니다
- 원본은 PostgreSQL이다: 설정은 `persona_versions`, 관찰은 메시지에서 `ai.register`·`ai.voice`가 계산한다.
  이 층은 그 둘을 한 상대 단위로 **통째로 다시 만드는 사본**이다(`style_projector.rebuild`). 고쳐 쓰지
  않는다 — 메시지가 지워지거나 화자가 바뀌면 그 상대의 층을 버리고 다시 만든다.
- 그래서 층에는 다시 만들 수 없는 것이 없다. 지워도 잃는 것이 없다.

무엇을 싣지 않는가
- 대화 본문. 근거는 메시지 id(`c3:m08`)로만 남긴다. 말버릇 줄은 `ai.voice`의 닫힌 목록에서만 나온다.
  본문에서 오는 글자는 호칭 한 가지다(설정 제안과 같은 값).
- 설정의 자유 입력(`notes`, 선호·금지 표현). 축 값과 호칭만 싣는다 — 사용자가 쓴 문장을 두 곳에 두지
  않는다. 필요하면 읽는 쪽이 `version`으로 PostgreSQL에서 가져온다.
- 계기 사건의 이름. `TRIGGERED_BY` 간선으로만 잇는다 — 그 사건이 그래프에서 지워지면 계기도 함께 사라진다.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from app.ai.register import RegisterProfile, Segment
from app.ai.register_gap import Gap, persona_gaps
from app.domain.contact import Contact
from app.domain.persona import PersonaVersion

MAX_EVIDENCE_IDS = 50  # 구간마다 남기는 근거 메시지 id 수 (그 구간의 최근 것부터). `count`는 전체 건수다

RegisterKind = Literal["speech", "address"]


@dataclass(frozen=True)
class StyleTarget:
    """목표: 사용자가 이 상대에게 쓰겠다고 저장한 설정 (`PersonaSettings`의 축과 호칭)."""

    version: int
    formality: int
    friendliness: int
    directness: int
    length: str
    emoji: str
    address_term: str | None = None


@dataclass(frozen=True)
class StyleTrigger:
    """말투 구간이 시작된 계기로 보이는 사건 (사건 그래프의 `Event` 노드)."""

    event_uuid: str
    event: str  # 사건 이름. 저장하지 않는다 — 읽을 때 `TRIGGERED_BY` 끝의 노드에서 가져온다
    at: datetime | None = None  # 그 사건을 처음 말한 메시지의 시각


@dataclass(frozen=True)
class StyleRegister:
    """관찰: 같은 말투(또는 호칭)가 이어진 구간 하나 (`ai.register.Segment`).

    `value`는 말투면 hapsyo / haeyo / hae, 호칭이면 호칭 문자열. `status`는 confirmed / candidate / previous.
    """

    kind: RegisterKind
    value: str
    start: datetime
    end: datetime | None
    count: int
    status: str
    message_ids: tuple[str, ...] = ()
    trigger: StyleTrigger | None = None


@dataclass(frozen=True)
class StyleVoice:
    """관찰: 말버릇 (`ai.voice.voice_traits`의 줄 그대로)."""

    based_on: int
    traits: tuple[str, ...]


@dataclass(frozen=True)
class StyleLayer:
    """한 상대의 말투 층 전체. `GraphStore.replace_style_layer`가 통째로 쓰고 `read_style_layer`가 읽는다."""

    contact_id: str
    name: str  # 상대의 지금 이름 (별칭)
    built_at: datetime
    based_on_messages: int = 0  # 관찰에 쓴 내 메시지 수
    unknown_messages: int = 0  # 그중 말투를 알 수 없던 메시지 수
    senior_hint: bool = False  # 호칭의 직함으로 본 '상대가 윗사람'
    two_valued: tuple[tuple[str, int], ...] = ()  # 최근에 두 말투가 섞여 있으면 (단계, 건수)들 — 상황별 말투
    target: StyleTarget | None = None
    registers: tuple[StyleRegister, ...] = ()  # 말투 구간(시간 순) 뒤에 호칭 구간(시간 순)
    voice: StyleVoice | None = None
    gaps: tuple[Gap, ...] = ()
    entity_uuid: str | None = None  # 사건 그래프의 상대 노드 (`SAME_AS`). 없으면 None

    @property
    def speech(self) -> tuple[StyleRegister, ...]:
        return tuple(r for r in self.registers if r.kind == "speech")

    @property
    def address(self) -> tuple[StyleRegister, ...]:
        return tuple(r for r in self.registers if r.kind == "address")

    @property
    def empty(self) -> bool:
        """목표도 관찰도 없다 — 쓸 것이 없는 층."""
        return self.target is None and not self.registers and self.voice is None


def _utc(moment: datetime) -> datetime:
    """시간대 없는 시각은 UTC로 본다 (`ai.register`와 같다). 저장은 UTC로 통일한다."""
    return (moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)).astimezone(UTC)


def _register(kind: RegisterKind, seg: Segment, trigger: StyleTrigger | None = None) -> StyleRegister:
    return StyleRegister(
        kind=kind,
        value=seg.value,
        start=_utc(seg.start),
        end=_utc(seg.end) if seg.end is not None else None,
        count=seg.count,
        status=seg.status,
        message_ids=tuple(seg.message_ids[-MAX_EVIDENCE_IDS:]),
        trigger=trigger,
    )


def _target(persona: PersonaVersion) -> StyleTarget:
    s = persona.settings
    return StyleTarget(
        version=persona.version,
        formality=s.formality,
        friendliness=s.friendliness,
        directness=s.directness,
        length=s.length,
        emoji=s.emoji,
        address_term=(s.address_term or "").strip() or None,
    )


def assemble_style_layer(
    contact: Contact,
    persona: PersonaVersion | None,
    profile: RegisterProfile | None,
    voice: tuple[int, Sequence[str]] | None,
    *,
    built_at: datetime,
    entity_uuid: str | None = None,
    trigger: StyleTrigger | None = None,
    changed: Segment | None = None,
) -> StyleLayer:
    """설정(목표)과 프로필·말버릇(관찰)을 한 상대의 층으로 묶는다. 순수 함수.

    `profile`은 `ai.register.build_profile`의 결과(내 메시지가 없으면 None), `voice`는
    `ai.voice.voice_traits`의 결과다. `trigger`는 `changed` 구간(`ai.register.changed_segment` — 말투가
    바뀐 확정 구간)에만 붙는다. 제안 카드·그래프 화면과 같은 구간에 같은 계기가 붙게 하려는 것이다.
    목표와 관찰이 둘 다 있을 때만 차이(`gaps`)를 계산한다.
    """
    registers: list[StyleRegister] = []
    if profile is not None:
        registers.extend(
            _register("speech", seg, trigger if changed is not None and seg is changed else None)
            for seg in profile.speech
        )
        registers.extend(_register("address", seg) for seg in profile.address)
        if profile.candidate_address is not None:
            # 확정된 호칭 뒤에 한 번 나온 다른 호칭. 확정된 것을 밀어내지 않고 후보로 따로 둔다
            registers.append(_register("address", profile.candidate_address))
    return StyleLayer(
        contact_id=str(contact.id),
        name=contact.alias,
        built_at=_utc(built_at),
        based_on_messages=profile.observations if profile is not None else 0,
        unknown_messages=profile.unknown if profile is not None else 0,
        senior_hint=profile.senior_hint if profile is not None else False,
        two_valued=tuple(sorted((profile.two_valued or {}).items())) if profile is not None else (),
        target=_target(persona) if persona is not None else None,
        registers=tuple(registers),
        voice=StyleVoice(based_on=voice[0], traits=tuple(voice[1])) if voice is not None else None,
        gaps=tuple(persona_gaps(profile, persona.settings))
        if profile is not None and persona is not None
        else (),
        entity_uuid=entity_uuid,
    )
