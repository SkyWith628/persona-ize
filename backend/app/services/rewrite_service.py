"""첨삭 서비스: 입력 검증 → 소유권 확인 → 멱등성 → 조건 결정(auto) → 사용량 → 워크플로 → 저장.

- 멱등성: `Idempotency-Key` + **요청 그대로의** 입력 해시(조건 `auto`도 `auto`인 채로). auto가 고르는 조건은
  그 사이 대화를 가져오면 달라질 수 있으므로, 고른 값이 아니라 요청 값을 해시한다.
  같은 키의 요청이 겹치면 (사용자, 키) 잠금으로 한 번에 하나씩 처리해 모델을 한 번만 부른다.
- 저장에서 실패할 값(128자를 넘는 키, 저장할 수 없는 문자)은 모델을 부르기 전에 422로 돌려보낸다.
- 저장되는 조건(`rewrite_requests.condition`)과 응답의 `condition`은 실제 적용된 A~D.
- 사용량: 모델을 부르기 전에 한도 확인 → 요청 수 예약 → "진행 중" 등록을 **한 번에 하나씩** 한다
  (`_admit`, 프로세스 안 잠금). 토큰은 호출이 끝나야 기록되므로, 그 사이에 들어온 요청은
  "기록된 토큰 + 진행 중 요청 수 × 요청당 추정"으로 본다 — 동시에 수십 건을 보내 한도를 몇 배씩
  넘기지 못하게 (2026-11-11 검토). 서버 프로세스가 여럿이면 프로세스 사이의 경합은 남는다.
- 모델 호출이 실패·시간 초과로 끝나도 보낸 프롬프트만큼의 추정 입력 토큰을 사용량에 더한다
  (`token_usage.estimated_input_tokens` — 워크플로가 채운다).
- 말투 프로필(graph-redesign 5.2·5.3, 둘 다 기본은 꺼짐): 내가 이 상대에게 보낸 메시지에서 규칙으로
  계산한다(모델 호출 없음). 저장된 설정이 **없는** 요청(auto가 C·D를 고른 경우)에는 [관계 상태] 블록을
  프롬프트에 붙이고, 저장된 설정이 **있는** 요청에는 문장을 건드리지 않고 경고만 덧붙인다 — 명시적
  설정이 이긴다. 프로필 계산이 실패하면 기록만 남기고 예전과 똑같이 첨삭한다.
- 그래프의 말투 층 읽기(`STYLE_LAYER_READ`, 기본 꺼짐 — docs/knowledge-graph.md 11절의 4단계): 켜면 위
  프로필과 말투 지문을 메시지에서 다시 계산하는 대신 **상대 id로 저장된 층을 한 번 읽어** 만든다. 층에서
  되살린 프로필을 계산한 프로필과 같은 함수에 넘기므로 블록·경고·지문의 글자가 같다. 층을 믿지 못하면
  (없음, 읽기 실패, 낡음, 요청에 `as_of`가 있음) 메시지에서 계산하는 예전 경로로 물러난다 — `_style_layer`.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING
from uuid import UUID

from pydantic import BaseModel, Field

from app.ai.workflow import RewriteWorkflow
from app.core.config import Settings
from app.core.errors import InvalidInputError, UsageLimitError, VersionConflictError
from app.domain.contact import Contact
from app.domain.conversation import SpeakerRole, exception_kind
from app.domain.persona import PersonaSettings, PersonaVersion
from app.domain.rewrite import (
    IDEMPOTENCY_KEY_MAX,
    Condition,
    Feedback,
    RewriteInput,
    RewriteRecord,
    RewriteResult,
)
from app.domain.usage import BudgetExceededError, UsageStatus, usage_day
from app.importers.base import has_unstorable_text
from app.repositories.base import ContactRepo, ConversationRepo, RewriteRepo
from app.repositories.usage import UsageRepo
from app.services.locks import KeyedLocks

if TYPE_CHECKING:
    from app.ai.register import RegisterProfile
    from app.graph.store import GraphStore
    from app.graph.style_layer import StyleLayer

log = logging.getLogger(__name__)

# 말투 층을 읽어 만든 결과의 검색기 버전 문자열 끝에 붙인다 — 실행 기록(`rewrite_results.retrieval_version`)
# 에서 계산 경로와 구분하려는 것이다. 결과 글자는 같아야 하므로 이 표시 말고는 다르지 않다.
# 열은 200자다(0004). 가장 긴 조합(문체 버전 + `+gate` + 그래프 버전 + `+inv-artifacts`)에 붙여도 100자 안팎.
STYLE_LAYER_MARK = "+style-layer"
RETRIEVAL_VERSION_MAX = 200

# 진행 중인 요청 하나가 쓸 토큰의 추정값. 끝난 요청의 실제 사용량으로 조금씩 맞춰 간다.
DEFAULT_REQUEST_TOKENS = 2_000
MIN_REQUEST_TOKENS, MAX_REQUEST_TOKENS = 500, 20_000


def _input_hash(inp: RewriteInput) -> str:
    """요청 본문의 해시. 새 선택 필드는 기본값일 때 넣지 않는다 — 예전 요청의 해시가 그대로 유지된다."""
    payload = inp.model_dump(mode="json")
    if payload.get("adjust") is None:
        payload.pop("adjust", None)
    if payload.get("channel") == "web":
        payload.pop("channel", None)
    # 서버가 내 과거 메시지에서 만들어 붙이는 값이다 — 요청 본문이 아니므로 해시에 넣지 않는다
    payload.pop("register_block", None)
    payload.pop("voice_block", None)
    return hashlib.sha256(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def persona_register_warnings(profile: RegisterProfile, persona: PersonaSettings) -> list[str]:
    """저장된 설정과 관찰된 말투 프로필이 어긋나는 점 (graph-redesign 5.2). 순수 함수.

    경고는 사용자에게 보여 주는 안내일 뿐이다 — 첨삭 문장과 설정은 바꾸지 않는다. 무엇을 어긋남으로
    보는지는 `ai.register_gap.persona_gaps`가 정한다(그래프의 말투 층과 같은 규칙). 여기서는 문장만 만든다.
    - 관찰된 호칭이 설정에 없음 / 설정의 호칭과 다름: 1회뿐이어도 횟수를 밝혀 알린다.
    - 설정과 최근 말투 불일치: 반말/존댓말 경계에서 갈릴 때만.
    """
    # 꺼 둔 서버는 말투 분류기를 올리지 않는다 — 경고를 만들 때만 가져온다.
    from app.ai.register import LEVEL_KO
    from app.ai.register_gap import persona_gaps

    out: list[str] = []
    for gap in persona_gaps(profile, persona):
        if gap.kind == "address_missing":
            out.append(
                f"최근 메시지에서 '{gap.observed}'(이)라고 불렀는데({gap.count}회 관찰) "
                "설정에는 호칭이 없습니다. 계속 쓰는 호칭이라면 설정에 추가해 주세요."
            )
        elif gap.kind == "address_differs":
            out.append(
                f"최근 메시지의 호칭 '{gap.observed}'({gap.count}회 관찰)이(가) "
                f"설정의 호칭 '{gap.target}'과(와) 다릅니다. 설정을 확인해 주세요."
            )
        else:
            side = "반말" if gap.target == "hae" else "존댓말"
            level = LEVEL_KO.get(gap.observed, gap.observed)
            out.append(
                f"설정은 격식 {persona.formality}({side})인데 최근 {gap.count}건은 {level}(으)로 "
                "보냈습니다. 설정을 확인해 주세요."
            )
    return out


@dataclass(frozen=True)
class Observed:
    """한 요청에 덧붙이는 관찰 (`RewriteService.observe`). 계산했든 말투 층에서 읽었든 같은 모양이다."""

    profile: RegisterProfile | None = None  # 설정 불일치 경고에 쓸 프로필 (경고를 낼 요청에만)
    register_block: str | None = None  # 프롬프트의 [관계 상태] 블록 (설정 없는 C·D 요청에만)
    voice_block: str | None = None  # 프롬프트의 [내 말투 지문] 블록 (C·D 요청에만)
    from_layer: bool = False  # 저장된 말투 층을 읽어 만들었다


class EvidenceMessage(BaseModel):
    speaker_role: SpeakerRole
    sent_at: datetime
    text: str


class EvidenceItem(BaseModel):
    """참고한 과거 표현 하나와, 지금 남아 있는 그 원문 메시지들."""

    id: str
    source_message_ids: list[str]
    messages: list[EvidenceMessage]


class Evidence(BaseModel):
    items: list[EvidenceItem] = Field(default_factory=list)
    missing: int = Field(0, description="원문이 모두 지워져 보여 줄 수 없는 근거 수")
    refs_recorded: bool = Field(
        True,
        description="이 결과에 근거의 출처 참조가 남아 있는가. 거짓이면 참조를 남기기 전에 만든 결과다",
    )


class RewriteService:
    def __init__(
        self,
        settings: Settings,
        contacts: ContactRepo,
        rewrites: RewriteRepo,
        workflow: RewriteWorkflow,
        usage: UsageRepo,
        *,
        conversations: ConversationRepo | None = None,
        graph_enabled: bool = False,
        register_state_block: bool = False,
        register_warnings: bool = False,
        voice_fingerprint: bool = False,
        style_layers: GraphStore | None = None,
    ) -> None:
        self._settings = settings
        self._contacts = contacts
        self._rewrites = rewrites
        self._workflow = workflow
        self._usage = usage
        # 조건 auto(쌓인 대화 자료 확인)·근거 원문 조회·그래프 사용량에 쓴다. 없으면 그 기능만 줄어든다.
        self._conversations = conversations
        self.graph_enabled = graph_enabled  # D 조건을 쓸 수 있는가 (NEO4J_URI)
        # 말투 프로필 쓰임새 (둘 다 꺼 두면 프로필을 계산하지 않고 결과가 예전과 글자까지 같다).
        # 블록: 저장된 설정이 없는 요청의 프롬프트에 [관계 상태]를 붙인다 (rewrite-v4부터 자리가 있다).
        # 경고: 저장된 설정이 있는 요청의 결과에 설정과 관찰이 어긋나는 점을 덧붙인다.
        self._register_state_block = register_state_block
        self._register_warnings = register_warnings
        # 내 말투 지문: C·D 요청의 프롬프트에 이 상대에게 보낸 내 메시지의 말버릇을 붙인다
        # (rewrite-v5부터 자리가 있다). 꺼 두면 메시지를 읽지 않고 프롬프트가 예전과 글자까지 같다.
        self._voice_fingerprint = voice_fingerprint
        # 말투 층을 읽을 저장소 (`STYLE_LAYER_READ`가 켜져 있고 층이 동기화되는 구성에서만 넣는다).
        # None이면 위 셋은 늘 메시지에서 계산한다 — 예전과 글자까지 같다.
        self._style_layers = style_layers
        # 진행 중(모델 호출이 끝나지 않은) 요청 — 프로세스 메모리. 한도 계산에만 쓴다.
        self._locks = KeyedLocks()
        self._in_flight: dict[str, int] = {}
        self._in_flight_total = 0
        self._request_tokens = DEFAULT_REQUEST_TOKENS

    def _validate(self, inp: RewriteInput, idempotency_key: str | None = None) -> None:
        """모델을 부르기 전에 걸러야 하는 것들 — 뒤늦게 저장에서 실패하면 비용만 쓰고 결과가 남지 않는다."""
        draft = inp.draft_text.strip()
        if not draft:
            raise InvalidInputError("원문이 비어 있습니다.")
        if len(draft) > self._settings.max_draft_chars:
            raise InvalidInputError(f"원문은 {self._settings.max_draft_chars}자 이내여야 합니다.")
        if len(inp.situation) > self._settings.max_situation_chars:
            raise InvalidInputError(f"상황 설명은 {self._settings.max_situation_chars}자 이내여야 합니다.")
        if has_unstorable_text([inp.draft_text, inp.situation]):
            raise InvalidInputError("원문이나 상황 설명에 저장할 수 없는 문자가 있습니다 (NUL 등).")
        if idempotency_key and (
            len(idempotency_key) > IDEMPOTENCY_KEY_MAX
            or not idempotency_key.isprintable()
            or has_unstorable_text(idempotency_key)
        ):
            raise InvalidInputError(
                f"Idempotency-Key는 {IDEMPOTENCY_KEY_MAX}자 이내의 보이는 문자여야 합니다."
            )

    def validate_input(self, inp: RewriteInput, idempotency_key: str | None = None) -> None:
        """`rewrite`가 맨 먼저 하는 입력 검사만 따로 돈다 (상대와 무관: 초안·상황 길이, 저장 못 할 문자, 키).

        묶음 경로(`POST /v1/rewrites/batch`)가 상대마다 나누기 전에 한 번 불러, 모든 상대에 똑같이 걸릴
        본문 오류를 요청 전체의 422로 돌려보낸다. 사용량은 쓰지 않는다.
        """
        self._validate(inp, idempotency_key)

    async def resolve_auto(self, user_id: str, contact: Contact, persona: PersonaVersion | None) -> Condition:
        """이 상대에 쓸 수 있는 가장 풍부한 조건.

        그래프 사용 가능 + 이 상대의 그래프 수집 메시지 ≥1 → D / 문체 묶음 ≥1 → C /
        페르소나 있음 → B / 아니면 A.
        C·D는 저장된 페르소나가 없어도 고른다 — 그때는 설정 없이 과거 표현(과 사실 맥락)만 참고한다.
        """
        if self._conversations is not None:
            stats = (await self._conversations.contact_stats(user_id, contact.id)).get(contact.id)
            if stats is not None:
                if self.graph_enabled and stats.graph_ingested >= 1:
                    return "D"
                if stats.episodes >= 1:
                    return "C"
        return "B" if persona is not None else "A"

    async def _register_profile(self, inp: RewriteInput, contact: Contact) -> RegisterProfile | None:
        """이 상대에 대한 내 말투 프로필 (요청의 `as_of` 이전 메시지만). 어떤 이유로든 못 만들면 None.

        프로필은 덧붙이는 정보다 — 여기서 난 오류로 첨삭이 실패해서는 안 된다. 오류는 종류만 남긴다
        (예외 문장에는 대화 원문이 섞일 수 있다).
        """
        try:
            from app.ai.register import build_profile

            as_of = inp.as_of
            if as_of is not None and as_of.tzinfo is None:
                as_of = as_of.replace(tzinfo=UTC)
            if self._conversations is None:
                return None
            from app.ai.register_source import own_messages, recent_before

            # 제안과 같은 입력(as_of 이전, 최근 500건)만 넘긴다. 정규식 계산이라 이벤트 루프 밖에서 돈다 —
            # 요청마다 불리므로 루프에서 돌리면 가져온 대화가 많은 상대의 첨삭이 서버 전체를 세운다.
            messages = recent_before(await own_messages(self._conversations, inp.user_id, contact.id), as_of)
            if not messages:
                return None
            return await asyncio.to_thread(build_profile, messages, contact.alias, as_of=as_of)
        except Exception as exc:  # noqa: BLE001 - 프로필 계산의 어떤 장애든 프로필 없이 계속한다
            log.warning("register profile failed, continuing without it: %s", exception_kind(exc))
            return None

    async def _voice_block(self, inp: RewriteInput, contact: Contact) -> str | None:
        """이 상대에게 보낸 내 메시지의 말투 지문 (요청의 `as_of` 이전, 최근 500건). 못 만들면 None.

        덧붙이는 정보다 — 여기서 난 오류로 첨삭이 실패해서는 안 된다. 오류는 종류만 남긴다.
        """
        try:
            if self._conversations is None:
                return None
            from app.ai.register_source import own_messages, recent_before
            from app.ai.voice import render_voice_block

            as_of = inp.as_of
            if as_of is not None and as_of.tzinfo is None:
                as_of = as_of.replace(tzinfo=UTC)
            messages = recent_before(await own_messages(self._conversations, inp.user_id, contact.id), as_of)
            if not messages:
                return None
            # 정규식 집계라 이벤트 루프 밖에서 돈다 (말투 프로필과 같은 이유)
            return await asyncio.to_thread(render_voice_block, [text for _, _, text in messages])
        except Exception as exc:  # noqa: BLE001 - 지문 계산의 어떤 장애든 지문 없이 계속한다
            log.warning("voice fingerprint failed, continuing without it: %s", exception_kind(exc))
            return None

    async def _style_layer(
        self, inp: RewriteInput, contact: Contact, pv: PersonaVersion | None
    ) -> StyleLayer | None:
        """저장된 말투 층 — 이번 요청이 메시지에서 계산하는 대신 써도 될 때만. 아니면 None(계산 경로).

        층을 쓰지 않는 경우 (어느 것이든 예전 경로로 물러날 뿐 첨삭은 그대로 된다)
        - 읽을 저장소가 없다 (`STYLE_LAYER_READ` 꺼짐, 그래프 없음, `GRAPH_STYLE_LAYER` 꺼짐).
        - 요청에 `as_of`가 있다 (평가). 층은 "지금"의 사본이라 그 시점 이전만 본 프로필을 줄 수 없다.
        - 층이 없다 / 읽다가 실패했다 (종류만 남긴다).
        - 층이 낡았다 (`graph.style_layer.stale_reason`): 상대 이름, 목표의 설정 버전이 이번 요청이 쓰는
          설정 버전과 다름(설정 저장 뒤 다시 만들기 전 · 요청이 옛 버전을 지정), 내 메시지 수가 다름.
          메시지 수는 집계 질의(`contact_stats`)로 읽는다 — 메시지 본문을 읽지 않는다.
        """
        if self._style_layers is None or inp.as_of is not None or self._conversations is None:
            return None
        try:
            from app.graph.style_layer import stale_reason

            layer = await self._style_layers.read_style_layer(inp.user_id, str(contact.id))
            if layer is None:
                return None
            stats = (await self._conversations.contact_stats(inp.user_id, contact.id)).get(contact.id)
            reason = stale_reason(
                layer,
                alias=contact.alias,
                persona_version=pv.version if pv is not None else None,
                my_messages=stats.my_messages if stats is not None else 0,
            )
            if reason is not None:
                log.info("style layer is stale (%s), computing from messages instead", reason)
                return None
            return layer
        except Exception as exc:  # noqa: BLE001 - 층 읽기의 어떤 장애든 메시지에서 계산하는 경로로 간다
            log.warning("style layer read failed, computing from messages instead: %s", exception_kind(exc))
            return None

    @staticmethod
    def _from_style_layer(
        layer: StyleLayer, *, want_profile: bool, want_voice: bool
    ) -> tuple[RegisterProfile | None, str | None] | None:
        """층 → (말투 프로필, 말투 지문 블록). 필요한 것만 만든다. 못 만들면 None(계산 경로로 물러난다).

        프로필은 계산한 프로필과 같은 함수(`_state_block`·`_persona_warnings`)로 넘어가고, 지문은 계산
        경로와 같은 `voice_block_text`가 글자를 만든다 — 층이 최신이면 결과가 글자까지 같다.
        """
        try:
            from app.ai.voice import voice_block_text
            from app.graph.style_layer import profile_from_layer

            profile = profile_from_layer(layer) if want_profile else None
            voice = (
                voice_block_text(layer.voice.based_on, layer.voice.traits)
                if want_voice and layer.voice is not None
                else None
            )
            return profile, voice
        except Exception as exc:  # noqa: BLE001
            log.warning("style layer unusable, computing from messages instead: %s", exception_kind(exc))
            return None

    @property
    def reads_style_layer(self) -> bool:
        """말투 층을 읽도록 구성됐는가 (`STYLE_LAYER_READ` + 그래프 + `GRAPH_STYLE_LAYER`)."""
        return self._style_layers is not None

    async def observe(
        self, inp: RewriteInput, contact: Contact, pv: PersonaVersion | None, condition: Condition
    ) -> Observed:
        """이 요청에 덧붙일 관찰: 프롬프트의 두 블록과, 결과에 경고를 덧붙일 때 쓸 말투 프로필.

        필요한 요청에만 만든다. 설정이 없으면(auto가 C·D를 고른 경우) 상태 블록, 설정이 있으면 경고 — 한
        요청에 둘이 함께 나가지 않는다. A는 상대 정보를 쓰지 않는 기준선이라 뺀다. 말투 지문은 내 과거
        표현을 쓰는 조건(C·D)에만 붙인다 — A·B는 과거 대화를 쓰지 않는 조건이다.

        말투 층(`STYLE_LAYER_READ`): 믿을 수 있는 층이 있으면 메시지를 읽지 않고 층에서 만든다. 꺼져 있으면
        `_style_layer`를 부르지도 않는다 — 메시지에서 계산하는 예전 경로 그대로다.
        평가(`evals/run_eval.py --service-blocks`)도 워크플로를 직접 돌리기 전에 이것을 부른다.
        """
        want_block = self._register_state_block and pv is None and condition in ("C", "D")
        want_warnings = self._register_warnings and pv is not None and condition != "A"
        want_profile = want_block or want_warnings
        want_voice = self._voice_fingerprint and condition in ("C", "D")
        read: tuple[RegisterProfile | None, str | None] | None = None
        if self._style_layers is not None and (want_profile or want_voice):
            layer = await self._style_layer(inp, contact, pv)
            if layer is not None:
                read = self._from_style_layer(layer, want_profile=want_profile, want_voice=want_voice)
        if read is not None:
            profile, voice = read
        else:
            profile = await self._register_profile(inp, contact) if want_profile else None
            voice = await self._voice_block(inp, contact) if want_voice else None
        block = self._state_block(profile) if (want_block and profile is not None) else None
        return Observed(
            profile=profile if want_warnings else None,
            register_block=block,
            voice_block=voice,
            from_layer=read is not None,
        )

    def conclude(
        self, result: RewriteResult, observed: Observed, persona: PersonaSettings | None
    ) -> RewriteResult:
        """워크플로 결과에 관찰에서 나온 것을 덧붙인다: 설정 불일치 경고, 층을 읽었다는 표시.

        문장(result_text)과 검증 결과는 그대로 둔다.
        """
        if observed.from_layer:
            # 층을 읽어 만든 결과임을 실행 기록에 남긴다 (문장·경고·프롬프트는 계산 경로와 같다).
            marked = result.retrieval_version + STYLE_LAYER_MARK
            if len(marked) <= RETRIEVAL_VERSION_MAX:
                result = result.model_copy(update={"retrieval_version": marked})
        if observed.profile is not None and persona is not None:
            extra = [w for w in self._persona_warnings(observed.profile, persona) if w not in result.warnings]
            if extra:
                result = result.model_copy(update={"warnings": [*result.warnings, *extra]})
        return result

    @staticmethod
    def _state_block(profile: RegisterProfile) -> str | None:
        """[관계 상태] 블록 본문. 못 만들면 블록 없이 첨삭한다."""
        try:
            from app.ai.register_block import render_state_block

            return render_state_block(profile)
        except Exception as exc:  # noqa: BLE001
            log.warning("register state block failed: %s", exception_kind(exc))
            return None

    @staticmethod
    def _persona_warnings(profile: RegisterProfile, persona: PersonaSettings) -> list[str]:
        """설정과 관찰이 어긋나는 점. 못 만들면 경고 없이 결과를 낸다."""
        try:
            return persona_register_warnings(profile, persona)
        except Exception as exc:  # noqa: BLE001
            log.warning("register warnings failed: %s", exception_kind(exc))
            return []

    async def _admit(self, user_id: str, day: date) -> None:
        """한도 확인 → 요청 수 예약 → 진행 중 등록. 통과하면 반드시 `_release`로 짝을 맞춘다.

        사용자 한도를 먼저 알리고, 그다음 서비스 전체 차단기. 전체를 잠금 하나로 직렬화해서
        확인과 예약 사이에 다른 요청이 끼어들지 못한다.
        """
        s = self._settings
        async with self._locks.hold("admission"):
            used = await self._usage.get(user_id, day)
            if used.total_tokens >= s.usage_daily_token_limit:
                raise UsageLimitError(
                    f"오늘 토큰 한도({s.usage_daily_token_limit:,})를 모두 썼습니다. 내일 다시 시도하세요."
                )
            waiting = self._in_flight.get(user_id, 0) * self._request_tokens
            if used.total_tokens + waiting >= s.usage_daily_token_limit:
                raise UsageLimitError(
                    f"진행 중인 요청까지 합치면 오늘 토큰 한도({s.usage_daily_token_limit:,})에 "
                    "닿습니다. 진행 중인 요청이 끝난 뒤 다시 시도하세요."
                )
            if s.usage_global_daily_rewrite_limit or s.usage_global_daily_token_limit:
                total = await self._usage.totals(day)
                expected = total.total_tokens + self._in_flight_total * self._request_tokens
                over_rewrites = 0 < s.usage_global_daily_rewrite_limit <= total.rewrites
                over_tokens = 0 < s.usage_global_daily_token_limit <= expected
                if (over_rewrites or over_tokens) and used.rewrites < s.usage_daily_rewrite_limit:
                    # 사용자 자신의 한도도 찼으면 아래 예약에서 usage_exceeded로 알린다.
                    raise BudgetExceededError(
                        "오늘 서비스 전체 사용 한도에 닿았습니다. 개인 한도와는 별개이며, "
                        "내일 다시 시도해 주세요."
                    )
            reserved = await self._usage.reserve_rewrite(user_id, day, s.usage_daily_rewrite_limit)
            if reserved is None:
                raise UsageLimitError(
                    f"오늘 첨삭 요청 한도({s.usage_daily_rewrite_limit}회)를 모두 썼습니다. "
                    "내일 다시 시도하세요."
                )
            self._in_flight[user_id] = self._in_flight.get(user_id, 0) + 1
            self._in_flight_total += 1

    def _release(self, user_id: str) -> None:
        left = self._in_flight.get(user_id, 0) - 1
        if left > 0:
            self._in_flight[user_id] = left
        else:
            self._in_flight.pop(user_id, None)
        self._in_flight_total = max(self._in_flight_total - 1, 0)

    def _learn(self, tokens: int) -> None:
        """끝난 요청의 사용량으로 요청당 추정값을 맞춘다 (이동 평균, 상·하한 안에서)."""
        if tokens > 0:
            blended = (self._request_tokens * 4 + tokens) // 5
            self._request_tokens = min(max(blended, MIN_REQUEST_TOKENS), MAX_REQUEST_TOKENS)

    async def rewrite(self, inp: RewriteInput, idempotency_key: str | None) -> RewriteRecord:
        self._validate(inp, idempotency_key)
        if not idempotency_key:
            return await self._rewrite(inp, None)
        # 같은 키의 요청이 겹치면(두 번 눌림, 재시도) 한 번에 하나씩 처리한다: 뒤 요청은 앞 요청이 저장한
        # 결과를 돌려받는다. 예전에는 둘 다 모델을 부르고 한쪽이 유일 제약에 걸려 409였다.
        async with self._locks.hold(("idempotency", inp.user_id, idempotency_key)):
            return await self._rewrite(inp, idempotency_key)

    async def _rewrite(self, inp: RewriteInput, idempotency_key: str | None) -> RewriteRecord:
        contact = await self._contacts.get(inp.user_id, inp.contact_id)  # 소유권: 없으면 404

        input_hash = _input_hash(inp)
        if idempotency_key:
            existing = await self._rewrites.find_by_idempotency(inp.user_id, idempotency_key)
            if existing is not None:
                if existing.input_hash != input_hash:
                    raise VersionConflictError("같은 Idempotency-Key로 다른 본문이 요청되었습니다.")
                return existing

        if inp.persona_version is not None:
            pv = await self._contacts.get_persona(inp.user_id, inp.contact_id, inp.persona_version)
        else:
            pv = await self._contacts.latest_persona(inp.user_id, inp.contact_id)
        condition: Condition
        if inp.condition == "auto":
            condition = await self.resolve_auto(inp.user_id, contact, pv)
        else:
            condition = inp.condition
            if pv is None and condition != "A":
                raise InvalidInputError(
                    "이 상대에게 저장된 페르소나가 없습니다. 먼저 설정을 저장하세요 (A 조건은 예외)."
                )

        # 사용량: 모델을 부르기 전에 한도를 확인하고 요청 수를 예약한다 (진행 중 요청까지 센다).
        day = usage_day(offset_hours=self._settings.usage_day_offset_hours)
        await self._admit(inp.user_id, day)
        try:
            observed = await self.observe(inp, contact, pv, condition)
            # register_block·voice_block은 서버만 채운다 — 호출 쪽이 넣어 온 값은 쓰지 않는다.
            run_input = inp.model_copy(
                update={
                    "condition": condition,
                    "register_block": observed.register_block,
                    "voice_block": observed.voice_block,
                }
            )
            result = await self._workflow.run(run_input, contact, pv.settings if pv else None)
            result = self.conclude(result, observed, pv.settings if pv else None)
            # 실패·시간 초과한 호출은 실제 토큰 수를 모른다 — 보낸 프롬프트만큼의 추정치를 입력에 더한다.
            input_tokens = result.token_usage.get("input_tokens", 0) + result.token_usage.get(
                "estimated_input_tokens", 0
            )
            output_tokens = result.token_usage.get("output_tokens", 0)
            await self._usage.add_tokens(inp.user_id, day, input_tokens, output_tokens)
            self._learn(input_tokens + output_tokens)
        finally:
            self._release(inp.user_id)
        try:
            return await self._rewrites.save(
                user_id=inp.user_id,
                contact_id=inp.contact_id,
                persona_version_id=pv.id if pv else None,
                draft_version=inp.draft_version,
                input_hash=input_hash,
                idempotency_key=idempotency_key,
                result=result,
                condition=condition,
                channel=inp.channel,
            )
        except VersionConflictError:
            # 다른 서버 프로세스가 같은 키의 요청을 방금 저장했다 (프로세스 안에서는 위 잠금이 막는다).
            # 본문이 같으면 그 결과를 돌려준다.
            if idempotency_key:
                other = await self._rewrites.find_by_idempotency(inp.user_id, idempotency_key)
                if other is not None and other.input_hash == input_hash:
                    return other
            raise

    async def get(self, user_id: str, request_id: UUID) -> RewriteRecord:
        return await self._rewrites.get(user_id, request_id)

    async def history(
        self, user_id: str, contact_id: UUID | None, limit: int, before: datetime | None = None
    ) -> list[RewriteRecord]:
        return await self._rewrites.list(user_id, contact_id, limit, before)

    async def feedback(self, user_id: str, fb: Feedback) -> Feedback:
        return await self._rewrites.save_feedback(user_id, fb)

    async def delete(self, user_id: str, request_id: UUID) -> None:
        """첨삭 이력 한 건 삭제 (결과·피드백 포함). 없거나 남의 것이면 404."""
        await self._rewrites.delete(user_id, request_id)

    async def delete_by_contact(self, user_id: str, contact_id: UUID) -> int:
        """한 상대의 첨삭 이력을 모두 지운다. 지운 수."""
        await self._contacts.get(user_id, contact_id)  # 소유권: 없으면 404
        return await self._rewrites.delete_by_contact(user_id, contact_id)

    async def evidence(self, user_id: str, request_id: UUID) -> Evidence:
        """참고한 과거 표현의 **지금 남아 있는** 원문.

        결과에는 근거 id → 출처 메시지 참조만 있고 원문 사본은 없다. 대화방을 지우면 여기서도 사라진다.
        참조가 없는 옛 결과는 `refs_recorded=False`(items·missing은 비어 있다)로 알린다.
        """
        rec = await self._rewrites.get(user_id, request_id)
        if rec.result.evidence_ids and not rec.result.evidence_refs:
            # 출처 참조를 남기기 전에 만든 결과다. 원문이 지워진 것(missing)과 구분해 알린다 —
            # 예전에는 근거 수만큼 missing으로 세어 '대화를 지웠다'는 뜻으로 읽혔다.
            return Evidence(refs_recorded=False)
        refs = {eid: rec.result.evidence_refs.get(eid, []) for eid in rec.result.evidence_ids}
        wanted = sorted({ref for ids in refs.values() for ref in ids})
        found = (
            await self._conversations.find_messages(user_id, wanted)
            if (wanted and self._conversations is not None)
            else {}
        )
        out = Evidence()
        for eid, ids in refs.items():
            messages = sorted((found[ref] for ref in ids if ref in found), key=lambda m: m.sent_at)
            if not messages:
                out.missing += 1
                continue
            out.items.append(
                EvidenceItem(
                    id=eid,
                    source_message_ids=[ref for ref in ids if ref in found],
                    messages=[
                        EvidenceMessage(speaker_role=m.speaker_role, sent_at=m.sent_at, text=m.text)
                        for m in messages
                    ],
                )
            )
        return out

    async def usage(self, user_id: str) -> UsageStatus:
        day = usage_day(offset_hours=self._settings.usage_day_offset_hours)
        used = await self._usage.get(user_id, day)
        graph_used = 0
        if self._conversations is not None:
            # 그래프 수집 상한이 보는 값과 같다: max(지금 그래프에 든 양, 오늘 넣은 양).
            # 오늘 넣었다가 지운 것도 오늘은 남는다. 그래프를 꺼 둔 서버에서도 예전에 넣은 것이 있으면
            # 그대로 보인다 (데이터 요약의 graph_ingested와 어긋나지 않게).
            graph_used = max(
                await self._conversations.graph_units_in_graph(user_id),
                await self._conversations.graph_usage(day, user_id),
            )
        return UsageStatus(
            day=day,
            rewrites=used.rewrites,
            rewrite_limit=self._settings.usage_daily_rewrite_limit,
            input_tokens=used.input_tokens,
            output_tokens=used.output_tokens,
            token_limit=self._settings.usage_daily_token_limit,
            graph_messages_ingested=graph_used,
            graph_message_cap=self._settings.graph_ingest_user_message_cap,
        )
