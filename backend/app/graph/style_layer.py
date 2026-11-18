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

읽는 쪽 (4단계, 2026-11-18)
- 첨삭 경로(`services/rewrite_service.py`, `STYLE_LAYER_READ`)가 첫 독자다. 층을 한 번 읽어
  `profile_from_layer`로 프로필을 되살리고, 메시지에서 계산한 프로필에 쓰던 **같은 함수**(상태 블록·경고)에
  넘긴다 — 그래서 층이 최신이면 글자까지 같다. 말투 지문은 `voice`의 줄을 그대로 쓴다.
- 층은 사본이라 낡을 수 있다. 읽는 쪽은 `stale_reason`으로 싸게 견줄 수 있는 것(상대 이름, 목표의 설정
  버전, 내 메시지 수)을 견주고, 하나라도 다르면 층을 버리고 메시지에서 계산한다. 메시지 수가 같은 채로
  내용이 바뀐 경우(같은 수를 지우고 넣음)는 알아채지 못한다 — 그 틈은 동기화(`style_sync`)가 메운다.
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
    # 층을 만들 때 이 상대에게 보낸 내 메시지 전체 수 (관찰의 500건 상한을 적용하기 **전**). 읽는 쪽이
    # 지금의 수와 견주어 낡음을 알아챈다(`stale_reason`). None이면 모른다 — 이 값을 싣기 전에 쓴 층,
    # 또는 저장하지 않는 계산(조회 화면)이다. 모르는 층은 읽는 쪽이 믿지 않는다
    source_messages: int | None = None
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
    source_messages: int | None = None,
) -> StyleLayer:
    """설정(목표)과 프로필·말버릇(관찰)을 한 상대의 층으로 묶는다. 순수 함수.

    `profile`은 `ai.register.build_profile`의 결과(내 메시지가 없으면 None), `voice`는
    `ai.voice.voice_traits`의 결과다. `trigger`는 `changed` 구간(`ai.register.changed_segment` — 말투가
    바뀐 확정 구간)에만 붙는다. 제안 카드·그래프 화면과 같은 구간에 같은 계기가 붙게 하려는 것이다.
    목표와 관찰이 둘 다 있을 때만 차이(`gaps`)를 계산한다. `source_messages`는 저장하는 쪽(투영기)만
    넘긴다 — 상한을 적용하기 전의 내 메시지 수다.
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
        source_messages=source_messages,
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


# ── 읽는 쪽: 층 → 프로필, 낡음 판정 ────────────────────────────────────────────────────────────
# `ai.register`가 두 값 상태(`two_valued`)를 채우는 단계 순서. 층은 단계 이름 순으로 저장하므로 되살릴 때
# 이 순서로 돌려놓는다 (지금 쓰는 쪽은 비었는지만 보지만, 순서에 기대는 쓰임새가 생겨도 어긋나지 않게)
_LEVEL_ORDER = ("hapsyo", "haeyo", "hae")


def _segment(register: StyleRegister) -> Segment:
    return Segment(
        value=register.value,
        start=register.start,
        end=register.end,
        count=register.count,
        message_ids=register.message_ids,
        status=register.status,  # type: ignore[arg-type]  # 층에는 Segment의 세 값만 들어간다
    )


def profile_from_layer(layer: StyleLayer) -> RegisterProfile | None:
    """층의 관찰을 `ai.register.RegisterProfile`로 되살린다 (`assemble_style_layer`의 거꾸로). 순수 함수.

    관찰이 없는 층(내 메시지 0건)은 None — 메시지에서 계산하는 쪽도 메시지가 없으면 프로필을 만들지 않는다.
    되살린 프로필은 계산한 프로필과 아래 둘만 다르다. 둘 다 상태 블록·경고·차이 규칙이 읽지 않는 값이다.
    - 구간의 `message_ids`는 층이 남긴 최근 `MAX_EVIDENCE_IDS`개뿐이다 (`count`는 전체 건수 그대로).
      근거 id 전부가 필요한 쓰임새(제안 카드)는 층으로 옮기지 않는다.
    - 시각은 UTC로 통일돼 있다 (같은 순간이다).

    호칭 구간 끝의 후보: 층은 확정된 호칭 뒤에 한 번 나온 다른 호칭(`candidate_address`)을 호칭 구간의
    맨 끝에 후보로 덧붙여 둔다. 확정(confirmed) 바로 뒤의 후보(candidate)가 그것이다 — 확정된 호칭이
    하나도 없을 때는 앞 구간이 모두 previous라 이 모양이 나오지 않는다(`ai.register._address_segments`).
    """
    if layer.based_on_messages <= 0:
        return None
    speech = tuple(_segment(r) for r in layer.speech)
    address = [_segment(r) for r in layer.address]
    candidate: Segment | None = None
    if len(address) >= 2 and address[-1].status == "candidate" and address[-2].status == "confirmed":
        candidate = address.pop()
    counts = dict(layer.two_valued)
    two_valued = {level: counts.pop(level) for level in _LEVEL_ORDER if level in counts} | counts
    return RegisterProfile(
        speech=speech,
        address=tuple(address),
        current_speech=speech[-1] if speech else None,
        previous_speech=speech[-2] if len(speech) >= 2 else None,
        current_address=address[-1] if address else None,
        previous_address=address[-2] if len(address) >= 2 else None,
        two_valued=two_valued or None,
        senior_hint=layer.senior_hint,
        observations=layer.based_on_messages,
        unknown=layer.unknown_messages,
        candidate_address=candidate,
    )


def stale_reason(
    layer: StyleLayer, *, alias: str, persona_version: int | None, my_messages: int
) -> str | None:
    """이 층을 지금의 원본 대신 써도 되는가. 되면 None, 아니면 어긋난 것의 이름 (로그용, 닫힌 값).

    층을 읽는 쪽이 원본에서 **싸게** 알 수 있는 셋과 견준다. 하나라도 다르면 다시 만들기가 아직 안 돌았거나
    놓친 것이다 — 읽는 쪽은 층을 버리고 원본에서 계산한다.
    - `name`: 상대 별칭. 별칭의 이름이 호칭·호격 판정에 쓰이므로 이름이 바뀌면 구간이 달라질 수 있다.
    - `target`: 목표의 설정 버전이 이번에 쓰는 설정 버전과 다르다 (설정 저장 뒤 다시 만들기 전, 또는
      요청이 옛 버전을 지정함). 설정이 없으면 목표도 없어야 한다.
    - `messages`: 내 메시지 수가 층을 만들 때와 다르다 (가져오기 저장 뒤 다시 만들기 전, 놓친 동기화).
      수가 같은 채 내용이 바뀐 경우는 여기서 알 수 없다.
    """
    if layer.name != alias:
        return "name"
    if (layer.target.version if layer.target is not None else None) != persona_version:
        return "target"
    if layer.source_messages is None or layer.source_messages != my_messages:
        return "messages"
    return None
