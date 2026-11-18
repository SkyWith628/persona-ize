"""말투 층 4단계 — 첨삭 경로가 저장된 층을 읽는다 (`STYLE_LAYER_READ`, docs/knowledge-graph.md 11절).

핵심은 **같은 결과**다: 층이 최신이면 상태 블록·경고 문장·말투 지문, 그리고 모델에 가는 프롬프트의 글자가
메시지에서 계산한 경로와 완전히 같아야 한다(평가 재현성). 그래서 같은 데이터로 두 경로를 돌려 견준다.

- 층은 Neo4j에 들어가는 속성 사전을 거쳐 되읽는다(`StoredShapeStore`) — 저장 모양에서 잃는 것이 있으면
  여기서 드러난다. Cypher 자체는 돌지 않는다(실제 Neo4j 확인은 따로).
- 낡은 층(설정 버전·메시지 수·상대 이름이 다름), 없는 층, 읽기 실패, `as_of`가 있는 요청은 계산 경로로
  물러난다. 플래그가 꺼져 있으면 층이 있어도 읽지 않는다.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app.ai import register_source
from app.ai.register import RegisterProfile, Segment, build_profile
from app.ai.register_block import render_state_block
from app.ai.register_gap import persona_gaps
from app.ai.register_source import own_messages, recent_before
from app.ai.voice import render_voice_block, voice_block_text, voice_traits
from app.api import deps
from app.api.deps import build_state
from app.core.config import Settings
from app.domain.persona import PersonaSettings
from app.domain.rewrite import RewriteInput
from app.graph.store import _contact_props, _style_layer_from_rows
from app.graph.style_layer import (
    MAX_EVIDENCE_IDS,
    StyleLayer,
    assemble_style_layer,
    profile_from_layer,
    stale_reason,
)
from app.graph.style_projector import StyleLayerProjector
from app.repositories.memory import InMemoryRewriteRepo
from app.repositories.usage import InMemoryUsageRepo
from app.services.import_service import ImportMessage, ImportPayload, ImportService
from app.services.rewrite_service import (
    RETRIEVAL_VERSION_MAX,
    STYLE_LAYER_MARK,
    RewriteService,
    persona_register_warnings,
)
from app.services.synthetic_loader import load_synthetic, persona_for
from tests.test_graph import FakeGraphStore
from tests.test_graph_style_layer import NOW, _contact, _persona, _stored_rows
from tests.test_register_prompt import Env, _comparable

ROOT = Path(__file__).resolve().parents[2]
DATASET = ROOT / "data" / "synthetic" / "sample_conversations.json"
CHARACTERS = ROOT / "evals" / "characters.csv"

# 세 기능을 모두 켠 서비스 (블록·지문의 자리가 다 있는 프롬프트 버전으로)
FLAGS: dict[str, Any] = {
    "prompt_version": "rewrite-v5",
    "register_state_block": True,
    "register_warnings": True,
    "voice_fingerprint": True,
}
# 설정 없음(상태 블록) / 반말 설정(경고 둘) / 관찰과 맞는 설정(경고 없음) / 호칭만 다른 설정(경고 하나)
PERSONAS = [
    None,
    PersonaSettings(formality=1),
    PersonaSettings(formality=4, address_term="서연 파트장님"),
    PersonaSettings(formality=3, address_term="팀장님"),
]


def _through_storage(layer: StyleLayer) -> StyleLayer:
    """층을 Neo4j에 넣는 속성 사전으로 바꿨다가 되읽는다 (null 속성은 저장되지 않는다)."""
    props = {k: v for k, v in _contact_props(layer).items() if v is not None}
    return _style_layer_from_rows(
        {"contact_id": layer.contact_id, **props}, layer.entity_uuid, _stored_rows(layer)
    )


@dataclass
class StoredShapeStore(FakeGraphStore):
    """읽을 때마다 저장 모양을 거치고, 읽은 횟수를 센다."""

    reads: int = 0
    fail_read: bool = False

    async def read_style_layer(self, group_id, contact_id):  # noqa: ANN001, ANN201
        self.reads += 1
        if self.fail_read:
            raise ConnectionError("neo4j down")
        layer = self.styles.get((group_id, contact_id))
        return _through_storage(layer) if layer is not None else None  # type: ignore[arg-type]


class _Reads:
    """메시지 본문을 읽은 횟수 (`ai.register_source.own_messages` — 계산 경로만 부른다)."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.count = 0

        async def counting(*args: Any, **kwargs: Any) -> Any:
            self.count += 1
            return await own_messages(*args, **kwargs)

        monkeypatch.setattr(register_source, "own_messages", counting)


async def _layered(env: Env) -> tuple[StoredShapeStore, StyleLayerProjector]:
    store = StoredShapeStore()
    projector = StyleLayerProjector(store, env.contacts, env.conversations)
    await projector.rebuild("u", env.contact.id)
    return store, projector


# ── 같은 결과: 계산 경로 == 층 경로 ────────────────────────────────────────────────────────────
@pytest.mark.anyio
@pytest.mark.parametrize("persona", PERSONAS)
async def test_layer_path_gives_the_same_prompt_blocks_and_warnings(
    persona: PersonaSettings | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    env = Env()
    await env.load(persona)
    store, _ = await _layered(env)
    reads = _Reads(monkeypatch)

    computed = await env.service(**FLAGS).rewrite(env.request(), None)
    assert reads.count > 0 and store.reads == 0  # 꺼져 있으면 층을 읽지 않는다
    before = reads.count
    layered = await env.service(**FLAGS, style_layers=store).rewrite(env.request(), None)
    assert reads.count == before and store.reads == 1  # 메시지 본문을 읽지 않고 층을 한 번 읽었다

    # 모델에 간 프롬프트가 글자까지 같다
    assert env.provider.prompts[0] == env.provider.prompts[1]
    a, b = env.inputs
    assert (a.register_block, a.voice_block) == (b.register_block, b.voice_block)
    assert a.voice_block is not None and a.voice_block in env.provider.prompts[1]
    assert (a.register_block is not None) is (persona is None)  # 블록은 설정이 없을 때만
    # 결과도 같다 — 경고 문장까지. 다른 것은 층을 읽었다는 표시 하나
    assert layered.result.warnings == computed.result.warnings
    assert len(computed.result.warnings) == {0: 0, 1: 2, 2: 0, 3: 1}[PERSONAS.index(persona)]
    assert layered.result.retrieval_version == computed.result.retrieval_version + STYLE_LAYER_MARK
    assert _comparable(layered.result) == _comparable(computed.result) | {
        "retrieval_version": layered.result.retrieval_version
    }
    assert len(layered.result.retrieval_version) <= RETRIEVAL_VERSION_MAX


@pytest.mark.anyio
async def test_synthetic_contacts_get_the_same_blocks_and_warnings_from_the_layer() -> None:
    """합성 데이터의 모든 상대: 설정 없이(블록·지문), 설정을 저장하고(경고·지문) 두 경로를 견준다."""
    if not DATASET.exists():
        pytest.skip("합성 데이터가 없는 설치입니다 (backend만 복사한 이미지).")
    settings = Settings(  # type: ignore[call-arg]
        _env_file=None, llm_provider="fake", embedding_provider="fake", prompt_version="rewrite-v5"
    )
    state = build_state(settings)
    try:
        report = await load_synthetic(state, DATASET, "u", CHARACTERS)
        assert report.failed == []
        store = StoredShapeStore()
        projector = StyleLayerProjector(store, state.contacts, state.conversations)
        inputs: list[RewriteInput] = []
        run = state.workflow.run

        async def recording_run(inp, contact, persona):  # noqa: ANN001, ANN202
            inputs.append(inp)
            return await run(inp, contact, persona)

        state.workflow.run = recording_run  # type: ignore[method-assign]
        prompts: list[str] = []
        generate = state.workflow.provider.generate

        async def recording_generate(*, system: str, user: str):  # noqa: ANN202
            prompts.append(user)
            return await generate(system=system, user=user)

        state.workflow.provider.generate = recording_generate  # type: ignore[method-assign]

        def service(**extra: Any) -> RewriteService:
            return RewriteService(
                settings,
                state.contacts,
                InMemoryRewriteRepo(),
                state.workflow,
                InMemoryUsageRepo(),
                conversations=state.conversations,
                register_state_block=True,
                register_warnings=True,
                voice_fingerprint=True,
                **extra,
            )

        contacts = await state.contacts.list("u")
        assert len(contacts) >= 4
        blocks = voices = warned = 0
        for contact in contacts:
            written = await projector.rebuild("u", contact.id)
            assert written is not None
            layer = await store.read_style_layer("u", str(contact.id))
            assert layer is not None

            # 상태 블록: 메시지에서 계산한 프로필과 층에서 되살린 프로필이 같은 블록을 낸다
            mine = recent_before(await own_messages(state.conversations, "u", contact.id), None)
            profile = build_profile(mine, contact.alias)
            restored = profile_from_layer(layer)
            assert restored == profile
            block = render_state_block(profile)
            assert render_state_block(restored) == block
            blocks += block is not None
            assert layer.voice is None or voice_block_text(
                layer.voice.based_on, layer.voice.traits
            ) == render_voice_block([text for _, _, text in mine])

            # 첨삭: 설정이 없는 요청(상태 블록 + 지문) → 설정을 저장한 요청(경고 + 지문). auto는 C를 고른다
            request = RewriteInput(
                user_id="u", contact_id=contact.id, draft_text="내일 보자", draft_version=1
            )
            request = request.model_copy(update={"condition": "auto"})
            for persona in (None, persona_for(contact.relationship_type, contact.alias, CHARACTERS)):
                if persona is not None:
                    await state.contacts.save_persona("u", contact.id, persona, None)
                    await projector.rebuild("u", contact.id)
                computed = await service().rewrite(request, None)
                layered = await service(style_layers=store).rewrite(request, None)
                assert computed.condition == "C"
                assert prompts[-2] == prompts[-1]  # 모델에 간 글자가 같다
                a, b = inputs[-2:]
                assert (a.register_block, a.voice_block) == (b.register_block, b.voice_block)
                assert (a.register_block is not None) is (persona is None and block is not None)
                assert layered.result.warnings == computed.result.warnings
                assert layered.result.retrieval_version.endswith(STYLE_LAYER_MARK)
                assert _comparable(layered.result) == _comparable(computed.result) | {
                    "retrieval_version": layered.result.retrieval_version
                }
                voices += a.voice_block is not None
                warned += len(computed.result.warnings)
        # 견줄 것이 실제로 있었다: 블록·지문·경고가 나오는 상대가 있다
        assert blocks >= 1 and voices >= 1 and warned >= 1
    finally:
        await state.close()


# ── 층 → 프로필: 되살린 프로필이 계산한 프로필과 같은 글자를 낸다 ──────────────────────────────
def _at(minutes: int) -> datetime:
    return datetime(2026, 10, 1, 0, 0, tzinfo=UTC) + timedelta(minutes=minutes)


def _msgs(texts: list[str]) -> list[tuple[str, datetime, str]]:
    return [(f"c1:m{i:03d}", _at(i), text) for i, text in enumerate(texts)]


SHAPES: dict[str, tuple[str, list[str]]] = {
    # 반말과 해요체를 번갈아 쓴다 — 두 값 상태(`two_valued`): 블록도 말투 경고도 내지 않는다
    "two_valued": (
        "최유진",
        ["오늘 뭐 해?", "저녁 같이 먹어요.", "어디야?", "곧 도착해요.", "알겠어", "네 좋아요."],
    ),
    # 확정된 호칭('팀장님' 2회) 뒤에 한 번 나온 다른 호칭 — 층에는 호칭 구간 끝의 후보로 실린다
    "candidate_address": (
        "박지현",
        [
            "팀장님, 보고드립니다.",
            "팀장님, 자료 보냈습니다.",
            "네, 확인하겠습니다.",
            "지현 팀장님, 내일 뵙겠습니다.",
        ],
    ),
    # 확정된 호칭이 없다 — 마지막 것만 후보
    "address_candidates_only": ("이서연", ["서연아 밥 먹자", "나 먼저 갈게", "서연 파트장님, 공유드립니다."]),
    # 근거 id 상한(50)을 넘는 구간: 건수는 전체, id는 최근 것만
    "long_segment": ("박지현", ["네, 확인했습니다."] * (MAX_EVIDENCE_IDS + 10)),
    # 말투를 읽을 수 없는 메시지뿐 — 구간이 없다
    "unknown_only": ("최유진", ["ㅇㅋ", "ㅋㅋㅋ", "ㄱㄱ"]),
    # 반말에서 존댓말로 바뀜 (이전 구간 + 확정 구간)
    "changed": (
        "이서연",
        [
            "오늘 뭐 해?",
            "나 먼저 갈게",
            "알겠어",
            "네, 확인했습니다.",
            "내일 뵙겠습니다.",
            "자료 보냈습니다.",
        ],
    ),
}
SETTINGS = [
    PersonaSettings(formality=1),
    PersonaSettings(formality=3),
    PersonaSettings(formality=5, address_term="팀장님"),
    PersonaSettings(formality=2, address_term="부장님"),
]


def _cut_ids(seg: Segment | None) -> Segment | None:
    return replace(seg, message_ids=seg.message_ids[-MAX_EVIDENCE_IDS:]) if seg is not None else None


def _with_capped_ids(profile: RegisterProfile) -> RegisterProfile:
    """층이 남기는 만큼만 근거 id를 가진 프로필 (그 밖의 값은 그대로)."""
    speech = tuple(_cut_ids(s) for s in profile.speech)
    address = tuple(_cut_ids(s) for s in profile.address)
    return replace(
        profile,
        speech=speech,
        address=address,
        current_speech=speech[-1] if speech else None,
        previous_speech=speech[-2] if len(speech) >= 2 else None,
        current_address=address[-1] if address else None,
        previous_address=address[-2] if len(address) >= 2 else None,
        candidate_address=_cut_ids(profile.candidate_address),
    )


@pytest.mark.parametrize("shape", sorted(SHAPES))
def test_restored_profile_renders_the_same_block_and_warnings(shape: str) -> None:
    alias, texts = SHAPES[shape]
    messages = _msgs(texts)
    profile = build_profile(messages, alias)
    voice = voice_traits(texts)
    contact = _contact(alias)
    layer = _through_storage(
        assemble_style_layer(contact, None, profile, voice, built_at=NOW, source_messages=len(messages))
    )
    restored = profile_from_layer(layer)
    assert restored is not None

    # 근거 id 상한 말고는 계산한 프로필 그대로다 (두 값 상태·후보 호칭·알 수 없음 건수까지)
    assert restored == _with_capped_ids(profile)
    assert list(restored.two_valued or {}) == list(profile.two_valued or {})  # 단계 순서도 같다
    assert render_state_block(restored) == render_state_block(profile)
    for settings in SETTINGS:
        assert persona_register_warnings(restored, settings) == persona_register_warnings(profile, settings)
        # 층에 실린 차이(`gaps`)도 되살린 프로필에서 다시 계산한 것과 같다
        with_target = assemble_style_layer(contact, _persona(contact, settings), profile, None, built_at=NOW)
        assert list(_through_storage(with_target).gaps) == persona_gaps(restored, settings)
    assert (layer.voice is None) is (voice is None)
    if layer.voice is not None:
        assert voice_block_text(layer.voice.based_on, layer.voice.traits) == render_voice_block(texts)


def test_shapes_cover_what_they_claim() -> None:
    """위 표의 메시지가 정말 그 모양의 프로필을 내는가 (규칙이 바뀌어 견줄 것이 사라지면 알린다)."""
    built = {name: build_profile(_msgs(texts), alias) for name, (alias, texts) in SHAPES.items()}
    assert built["two_valued"].two_valued is not None
    assert render_state_block(built["two_valued"]) is None
    assert built["candidate_address"].candidate_address is not None
    assert built["candidate_address"].current_address is not None
    assert built["candidate_address"].current_address.status == "confirmed"
    assert built["candidate_address"].senior_hint is True
    only = built["address_candidates_only"]
    assert only.candidate_address is None and [s.status for s in only.address][-1] == "candidate"
    assert built["long_segment"].current_speech is not None
    assert built["long_segment"].current_speech.count == MAX_EVIDENCE_IDS + 10
    assert render_state_block(built["long_segment"]) == f"말투: 합쇼체 (최근 {MAX_EVIDENCE_IDS + 10}건)"
    assert built["unknown_only"].speech == () and built["unknown_only"].unknown == 3
    assert built["changed"].previous_speech is not None
    assert render_state_block(built["changed"]) is not None


def test_layer_without_observations_restores_no_profile() -> None:
    contact = _contact()
    target_only = assemble_style_layer(
        contact, _persona(contact, PersonaSettings()), None, None, built_at=NOW
    )
    assert profile_from_layer(_through_storage(target_only)) is None


# ── 낡음 판정 ──────────────────────────────────────────────────────────────────────────────────
def test_stale_reason_compares_name_target_version_and_message_count() -> None:
    contact = _contact()
    profile = build_profile(_msgs(SHAPES["changed"][1]), contact.alias)
    layer = assemble_style_layer(
        contact,
        _persona(contact, PersonaSettings(), version=3),
        profile,
        None,
        built_at=NOW,
        source_messages=6,
    )
    fresh = {"alias": "이서연", "persona_version": 3, "my_messages": 6}
    assert stale_reason(layer, **fresh) is None
    assert stale_reason(layer, **fresh | {"alias": "서연"}) == "name"
    assert stale_reason(layer, **fresh | {"persona_version": 4}) == "target"
    assert stale_reason(layer, **fresh | {"persona_version": None}) == "target"
    assert stale_reason(layer, **fresh | {"my_messages": 7}) == "messages"
    # 메시지 수를 싣기 전에 쓴 층(속성 없음)은 믿지 않는다
    old = replace(layer, source_messages=None)
    assert _through_storage(old).source_messages is None
    assert stale_reason(_through_storage(old), **fresh) == "messages"
    # 설정이 없는 상대의 층에는 목표도 없어야 한다
    bare = assemble_style_layer(contact, None, profile, None, built_at=NOW, source_messages=6)
    assert stale_reason(bare, **fresh | {"persona_version": None}) is None
    assert stale_reason(bare, **fresh) == "target"


async def _fallback_case(
    env: Env, store: StoredShapeStore, monkeypatch: pytest.MonkeyPatch, **request: Any
) -> None:
    """층 경로가 물러났는지: 메시지를 읽었고, 표시가 없고, 결과가 계산 경로와 완전히 같다."""
    reads = _Reads(monkeypatch)
    computed = await env.service(**FLAGS).rewrite(env.request(**request), None)
    before = reads.count
    layered = await env.service(**FLAGS, style_layers=store).rewrite(env.request(**request), None)
    assert reads.count > before
    assert STYLE_LAYER_MARK not in layered.result.retrieval_version
    assert env.provider.prompts[-2] == env.provider.prompts[-1]
    assert _comparable(layered.result) == _comparable(computed.result)


@pytest.mark.anyio
async def test_layer_built_for_an_older_persona_version_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """설정을 저장했는데 다시 만들기가 아직 안 돌았다 — 층의 목표는 옛 버전이다."""
    env = Env()
    await env.load(PersonaSettings(formality=1))
    store, projector = await _layered(env)
    saved = await env.contacts.save_persona(
        "u", env.contact.id, PersonaSettings(formality=4, address_term="서연 파트장님"), 1
    )
    assert saved.version == 2
    await _fallback_case(env, store, monkeypatch)
    assert env.inputs[-1].voice_block is not None

    # 요청이 옛 버전을 지정해도(층은 최신 설정의 사본이다) 층을 쓰지 않는다
    await projector.rebuild("u", env.contact.id)
    await _fallback_case(env, store, monkeypatch, persona_version=1)
    # 다시 만든 뒤의 보통 요청은 층을 쓴다
    fresh = await env.service(**FLAGS, style_layers=store).rewrite(env.request(), None)
    assert fresh.result.retrieval_version.endswith(STYLE_LAYER_MARK) and fresh.result.warnings == []


@pytest.mark.anyio
async def test_layer_behind_the_messages_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """메시지가 늘었는데 층은 그대로다 (가져오기 저장 뒤 다시 만들기 전, 놓친 동기화)."""
    env = Env()
    await env.load()
    store, _ = await _layered(env)
    conv = (await env.conversations.list("u", env.contact.id))[0]
    more = [
        ImportMessage(
            id="m11", speaker="me", sent_at="2026-10-22T09:00:00+09:00", text="API 문서 올렸습니다."
        ),  # type: ignore[arg-type]
    ]
    imports = ImportService(env.contacts, env.conversations, env.embedder)  # 동기화 없는 가져오기
    await imports.import_messages("u", conv.id, ImportPayload(messages=more))
    await _fallback_case(env, store, monkeypatch)
    assert env.inputs[-1].register_block is not None
    assert env.inputs[-1].register_block.splitlines()[0] == "말투: 합쇼체 (최근 3건)"  # 새 메시지까지 센다


@pytest.mark.anyio
async def test_renamed_contact_missing_layer_and_failing_read_fall_back(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    env = Env()
    await env.load()
    store, projector = await _layered(env)
    # 이름이 바뀌었다 (별칭의 이름이 호격 판정에 쓰인다)
    env.contact = await env.contacts.update("u", env.contact.id, alias="서연 파트장")
    await _fallback_case(env, store, monkeypatch)
    await projector.rebuild("u", env.contact.id)
    used = await env.service(**FLAGS, style_layers=store).rewrite(env.request(), None)
    assert used.result.retrieval_version.endswith(STYLE_LAYER_MARK)

    # 읽기가 실패해도 첨삭은 된다 — 로그에는 예외의 종류만
    store.fail_read = True
    with caplog.at_level("WARNING"):
        await _fallback_case(env, store, monkeypatch)
    assert "ConnectionError" in caplog.text and "neo4j down" not in caplog.text
    store.fail_read = False

    # 층이 없다
    store.styles.clear()
    await _fallback_case(env, store, monkeypatch)


@pytest.mark.anyio
async def test_requests_with_as_of_never_read_the_layer(monkeypatch: pytest.MonkeyPatch) -> None:
    """평가의 as_of: 층은 '지금'의 사본이라 그 시점 이전만 본 프로필을 줄 수 없다."""
    env = Env()
    await env.load()
    store, _ = await _layered(env)
    as_of = datetime(2026, 10, 20, 0, 0, tzinfo=UTC)
    await _fallback_case(env, store, monkeypatch, as_of=as_of)
    assert store.reads == 0
    block = env.inputs[-1].register_block
    assert block is not None and block.startswith("말투: 반말 (최근 ")  # 층(합쇼체)이 아니라 그 시점의 말투


@pytest.mark.anyio
async def test_layer_is_not_read_when_nothing_needs_it() -> None:
    """세 기능이 다 꺼져 있거나 A 조건이면 층을 읽지 않고 표시도 붙지 않는다."""
    env = Env()
    await env.load(PersonaSettings(formality=1))
    store, _ = await _layered(env)
    plain = await env.service(style_layers=store).rewrite(env.request(), None)
    baseline = await env.service(**FLAGS, style_layers=store).rewrite(env.request(condition="A"), None)
    assert store.reads == 0
    assert STYLE_LAYER_MARK not in plain.result.retrieval_version + baseline.result.retrieval_version


# ── 배선 ───────────────────────────────────────────────────────────────────────────────────────
def test_flag_is_off_by_default_and_needs_a_synced_graph(monkeypatch: pytest.MonkeyPatch) -> None:
    def settings(**overrides: Any) -> Settings:
        return Settings(_env_file=None, llm_provider="fake", embedding_provider="fake", **overrides)

    assert settings().style_layer_read is False
    assert build_state(settings()).rewrite_service._style_layers is None
    # 그래프가 없으면 켜도 읽을 곳이 없다
    assert build_state(settings(style_layer_read=True)).rewrite_service._style_layers is None

    store = FakeGraphStore()
    monkeypatch.setattr(deps, "_build_graph", lambda *args: (store, None, None))
    assert build_state(settings()).rewrite_service._style_layers is None
    assert build_state(settings(style_layer_read=True)).rewrite_service._style_layers is store
    # 층을 맞추지 않는 구성(GRAPH_STYLE_LAYER 꺼짐)의 층은 낡은 것이다 — 읽지 않는다
    unsynced = build_state(settings(style_layer_read=True, graph_style_layer=False))
    assert unsynced.rewrite_service._style_layers is None
