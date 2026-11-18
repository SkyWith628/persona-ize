"""그래프의 말투 층 (`graph/style_layer.py`, `graph/style_projector.py`) — Neo4j·LLM 없이.

- 조립: 설정(목표)과 프로필(관찰)이 한 층에 나란히 놓이고, 둘의 차이가 `gaps`로 나온다.
- 투영기: 메모리 저장소의 메시지·설정에서 층을 만들어 FakeGraphStore에 통째로 쓴다. 계기는 말투가 바뀐
  확정 구간에만 붙는다 (c3: 동기가 파트장이 된 대화, `test_register_suggest.py`와 같은 메시지·그래프).
- 저장 모양: `GraphitiStore`가 Neo4j에 넣는 속성 사전을 그대로 되읽어 같은 층이 나오는지 본다
  (Cypher 자체는 여기서 돌지 않는다 — 실제 Neo4j 확인은 따로 한다).
"""

from __future__ import annotations

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.ai.embeddings import FakeEmbedder
from app.ai.register_gap import Gap, persona_gaps
from app.core.errors import NotFoundError
from app.domain.contact import Contact
from app.domain.persona import PersonaSettings, PersonaVersion, default_persona
from app.graph.store import (
    _contact_props,
    _gap_props,
    _register_props,
    _style_layer_from_rows,
    _target_props,
    _voice_props,
)
from app.graph.style_layer import MAX_EVIDENCE_IDS, StyleLayer, StyleTrigger, assemble_style_layer
from app.graph.style_projector import StyleLayerProjector
from app.repositories.memory import InMemoryContactRepo, InMemoryConversationRepo
from app.services.import_service import ImportMessage, ImportPayload, ImportService
from tests.test_graph import FakeGraphStore
from tests.test_register_suggest import MINE, PEER, PROMOTED, _c3_graph, _profile, _seg, _t

NOW = datetime(2026, 11, 18, 3, 0, tzinfo=UTC)


def _contact(alias: str = "이서연") -> Contact:
    return Contact(id=uuid4(), user_id="u", alias=alias, relationship_type="colleague", created_at=NOW)


def _persona(contact: Contact, settings: PersonaSettings, version: int = 1) -> PersonaVersion:
    return PersonaVersion(
        id=uuid4(), user_id="u", contact_id=contact.id, version=version, settings=settings, created_at=NOW
    )


# ── 목표와 관찰의 차이 ─────────────────────────────────────────────────────────────────────────
def test_gaps_name_what_the_setting_lacks_and_only_cross_the_polite_boundary() -> None:
    # 격식 3(해요체)과 관찰된 합쇼체는 같은 존댓말 쪽이다 — 호칭만 어긋난다
    assert persona_gaps(PROMOTED, default_persona("colleague")) == [
        Gap("address_missing", "서연 파트장님", "", 1)
    ]
    # 반말 설정인데 존댓말로 보냈다. 이름만 덧붙은 호칭은 같은 말로 본다
    casual = PersonaSettings(formality=1, address_term="파트장님")
    assert persona_gaps(PROMOTED, casual) == [Gap("speech_side", "hapsyo", "hae", 2)]
    assert persona_gaps(PROMOTED, PersonaSettings(formality=4, address_term="팀장님")) == [
        Gap("address_differs", "서연 파트장님", "팀장님", 1)
    ]
    # 최근에 두 말투가 섞여 있으면 상황별 말투일 수 있어 말투 차이는 말하지 않는다
    mixed = _profile([_seg("hapsyo", 21, ["c3:m08", "c3:m10"])], two_valued={"hapsyo": 2, "hae": 2})
    assert persona_gaps(mixed, casual) == []


# ── 조립 ───────────────────────────────────────────────────────────────────────────────────────
def test_layer_puts_target_and_observation_side_by_side() -> None:
    contact = _contact()
    persona = _persona(contact, PersonaSettings(formality=1, friendliness=5, emoji="rare"), version=3)
    trigger = StyleTrigger(event_uuid="ev-promo", event="파트장 발령", at=_t(17, 17, 40))
    layer = assemble_style_layer(
        contact,
        persona,
        PROMOTED,
        (5, ["마침표: 문장 끝에 찍음 (5건 중 4건)"]),
        built_at=NOW,
        entity_uuid=PEER,
        trigger=trigger,
        changed=PROMOTED.current_speech,
    )

    assert (layer.contact_id, layer.name, layer.built_at) == (str(contact.id), "이서연", NOW)
    assert (layer.based_on_messages, layer.senior_hint, layer.entity_uuid) == (5, True, PEER)
    target = layer.target
    assert target is not None
    # 자유 입력(notes·선호·금지 표현)은 싣지 않는다 — 축과 호칭, 그리고 버전만
    assert (target.version, target.formality, target.friendliness, target.emoji) == (3, 1, 5, "rare")
    assert target.address_term is None

    assert [(r.value, r.count, r.status, r.message_ids) for r in layer.speech] == [
        ("hae", 3, "previous", ("c3:m02", "c3:m04", "c3:m06")),
        ("hapsyo", 2, "confirmed", ("c3:m08", "c3:m10")),
    ]
    # 시각은 UTC로 통일한다. 계기는 말투가 바뀐 구간에만 붙는다
    assert layer.speech[1].start == _t(21).astimezone(UTC) and layer.speech[1].start.tzinfo is UTC
    assert (layer.speech[0].end, layer.speech[1].end) == (_t(21).astimezone(UTC), None)
    assert (layer.speech[0].trigger, layer.speech[1].trigger) == (None, trigger)
    assert [(r.value, r.count, r.status) for r in layer.address] == [("서연 파트장님", 1, "candidate")]
    assert layer.voice is not None and layer.voice.traits == ("마침표: 문장 끝에 찍음 (5건 중 4건)",)
    assert layer.gaps == (
        Gap("address_missing", "서연 파트장님", "", 1),
        Gap("speech_side", "hapsyo", "hae", 2),
    )


def test_layer_without_target_or_without_observation() -> None:
    contact = _contact()
    # 설정이 없는 상대: 관찰만 있고 차이는 없다 (견줄 목표가 없다)
    observed = assemble_style_layer(contact, None, PROMOTED, None, built_at=NOW)
    assert observed.target is None and observed.gaps == () and len(observed.registers) == 3
    assert not observed.empty
    # 대화를 아직 가져오지 않은 상대: 목표만 있다
    wanted = assemble_style_layer(contact, _persona(contact, PersonaSettings()), None, None, built_at=NOW)
    assert wanted.target is not None and wanted.registers == () and wanted.gaps == ()
    assert not wanted.empty
    assert assemble_style_layer(contact, None, None, None, built_at=NOW).empty


def test_layer_keeps_two_valued_counts_and_caps_evidence_ids() -> None:
    ids = [f"c1:m{i:03d}" for i in range(MAX_EVIDENCE_IDS + 7)]
    profile = _profile([_seg("haeyo", 3, ids)], two_valued={"haeyo": 4, "hae": 2})
    layer = assemble_style_layer(_contact(), None, profile, None, built_at=NOW)
    assert layer.two_valued == (("hae", 2), ("haeyo", 4))
    # 근거 id는 최근 것만 남기되 건수는 전체다
    assert layer.speech[0].count == len(ids)
    assert layer.speech[0].message_ids == tuple(ids[-MAX_EVIDENCE_IDS:])


# ── 저장 모양: Neo4j에 넣는 속성 → 되읽기 ──────────────────────────────────────────────────────
def _stored_rows(layer: StyleLayer) -> list[tuple[str, dict, str | None, str | None, object]]:
    """`GraphitiStore.replace_style_layer`가 만드는 노드 속성을 `read_style_layer`의 행 모양으로."""
    rows: list[tuple[str, dict, str | None, str | None, object]] = []
    if layer.target is not None:
        rows.append(("HAS_TARGET", {"seq": 0, **_target_props(layer.target)}, None, None, None))
    for seq, register in enumerate(layer.registers):
        t = register.trigger
        rows.append(
            (
                "HAS_REGISTER",
                # Neo4j는 null 속성을 저장하지 않는다 — 되읽을 때는 키가 없다
                {k: v for k, v in {"seq": seq, **_register_props(register)}.items() if v is not None},
                t.event_uuid if t else None,
                t.event if t else None,
                t.at if t else None,
            )
        )
    if layer.voice is not None:
        rows.append(("HAS_VOICE", {"seq": 0, **_voice_props(layer.voice)}, None, None, None))
    rows.extend(
        ("HAS_GAP", {"seq": seq, **_gap_props(g)}, None, None, None) for seq, g in enumerate(layer.gaps)
    )
    return rows


def test_stored_properties_read_back_as_the_same_layer() -> None:
    contact = _contact()
    layer = assemble_style_layer(
        contact,
        _persona(contact, PersonaSettings(formality=1, address_term="팀장님")),
        _profile(
            [
                _seg("hae", 7, ["c3:m02", "c3:m04"], "previous", end=21),
                _seg("hapsyo", 21, ["c3:m08", "c3:m10"]),
            ],
            [_seg("서연 파트장님", 21, ["c3:m08"], "candidate")],
            two_valued=None,
            senior=True,
        ),
        (4, ["웃음 표시: 'ㅋㅋ'을 붙임 (4건 중 2건)", "자주 쓰는 말: '진짜'"]),
        built_at=NOW,
        entity_uuid=PEER,
        trigger=StyleTrigger(event_uuid="ev-promo", event="파트장 발령", at=_t(17, 17, 40)),
        changed=None,
        source_messages=9,
    )
    # changed를 주지 않으면 계기는 어느 구간에도 붙지 않는다
    assert all(r.trigger is None for r in layer.registers)

    stored = _contact_props(layer)
    # StyleContact 노드에 들어가는 것 — 이름과 건수·표시뿐이다 (본문·설정의 자유 입력 없음)
    assert stored == {
        "name": "이서연",
        "built_at": NOW,
        "based_on_messages": layer.based_on_messages,
        "unknown_messages": 0,
        "source_messages": 9,  # 상한 적용 전의 내 메시지 수 (읽는 쪽의 낡음 판정용)
        "senior_hint": True,
        "two_valued_levels": [],
        "two_valued_counts": [],
    }
    contact_props = {
        "contact_id": layer.contact_id,
        **stored,
        "built_at": layer.built_at.isoformat(),  # Neo4j 시간 값·ISO 문자열 어느 쪽이든 읽는다
    }
    rows = _stored_rows(layer)
    assert _style_layer_from_rows(contact_props, PEER, rows) == layer
    # 순서가 섞여 오거나 같은 구간이 두 줄로 와도(계기 간선이 둘) 같은 층이다
    shuffled = [*reversed(rows), rows[1]]
    assert _style_layer_from_rows(contact_props, PEER, shuffled) == layer
    # 메시지 수를 싣기 전에 쓴 층에는 그 속성이 없다 — 모름(None)으로 읽는다 (0으로 읽으면 안 된다)
    before = {k: v for k, v in contact_props.items() if k != "source_messages"}
    assert _style_layer_from_rows(before, PEER, rows).source_messages is None


def test_trigger_is_read_from_the_event_node_not_from_the_segment() -> None:
    contact = _contact()
    trigger = StyleTrigger(event_uuid="ev-promo", event="파트장 발령", at=_t(17, 17, 40))
    layer = assemble_style_layer(
        contact, None, PROMOTED, None, built_at=NOW, trigger=trigger, changed=PROMOTED.current_speech
    )
    # 구간 노드의 속성에는 사건 이름이 없다 — 사건이 지워지면 이름도 남지 않는다
    assert all("파트장 발령" not in str(_register_props(r)) for r in layer.registers)
    props = {"contact_id": layer.contact_id, "name": layer.name, "built_at": layer.built_at}
    assert _style_layer_from_rows(props, None, _stored_rows(layer)).speech[1].trigger == trigger
    # 사건 노드가 지워진 뒤: 간선이 없어 계기 없는 구간으로 읽힌다
    orphaned = [(rel, p, None, None, None) for rel, p, *_ in _stored_rows(layer)]
    assert _style_layer_from_rows(props, None, orphaned).speech[1].trigger is None


# ── 투영기 ─────────────────────────────────────────────────────────────────────────────────────
async def _world(store: FakeGraphStore, mine: list[tuple[str, str, str]]):  # noqa: ANN202
    contacts = InMemoryContactRepo()
    conversations = InMemoryConversationRepo()
    svc = ImportService(contacts, conversations, FakeEmbedder(dim=32))
    contact = await contacts.create("u", "이서연", "colleague")
    if mine:
        conv = await svc.create_conversation("u", contact.id, "방", "json", "c3", me_name="김민수")
        messages = [ImportMessage(id=key, speaker="me", sent_at=at, text=text) for key, at, text in mine]
        await svc.import_messages("u", conv.id, ImportPayload(messages=messages))
    return contacts, contact, StyleLayerProjector(store, contacts, conversations)


@pytest.mark.anyio
async def test_rebuild_writes_the_whole_layer_with_the_trigger_event() -> None:
    store = _c3_graph()
    contacts, contact, projector = await _world(store, MINE[1:6])  # 반말 3건 → 10/21부터 합쇼체 2건
    await contacts.save_persona("u", contact.id, default_persona("colleague"), None)

    layer = await projector.rebuild("u", contact.id, now=NOW)
    assert layer is not None and store.style_writes == 1
    assert await store.read_style_layer("u", str(contact.id)) == layer

    assert (layer.based_on_messages, layer.entity_uuid, layer.built_at) == (5, PEER, NOW)
    assert layer.source_messages == 5  # 이 상대에게 보낸 내 메시지 전체 수 (상한 적용 전)
    assert layer.target is not None and (layer.target.version, layer.target.formality) == (1, 3)
    assert [(r.value, r.count, r.status) for r in layer.speech] == [
        ("hae", 3, "previous"),
        ("hapsyo", 2, "confirmed"),
    ]
    # 계기: 10/17 파트장 발령 (10/21의 회의록 공유는 새 말투로 쓴 첫 메시지 자신이 말한 사건이다)
    assert layer.speech[0].trigger is None
    assert layer.speech[1].trigger == StyleTrigger("ev-promo", "파트장 발령", _t(17, 17, 40))
    # 호칭도 구간이다: 반말 시절의 '서연아' 뒤에 한 번 나온 '서연 파트장님'
    assert [(r.value, r.status) for r in layer.address] == [
        ("서연아", "previous"),
        ("서연 파트장님", "candidate"),
    ]
    assert layer.gaps == (Gap("address_missing", "서연 파트장님", "", 1),)
    assert layer.voice is None or layer.voice.based_on == 5

    # 설정을 바꾸고 다시 만들면 통째로 바뀐다 (고쳐 쓰지 않는다)
    await contacts.save_persona(
        "u", contact.id, PersonaSettings(formality=4, address_term="서연 파트장님"), 1
    )
    again = await projector.rebuild("u", contact.id, now=NOW)
    assert again is not None and again.target is not None
    assert (again.target.version, again.target.address_term, again.gaps) == (2, "서연 파트장님", ())
    assert await store.read_style_layer("u", str(contact.id)) == again and len(store.styles) == 1


@pytest.mark.anyio
async def test_rebuild_without_the_event_graph_still_writes_the_observation() -> None:
    store = FakeGraphStore()  # 상대 노드가 없다 (아직 수집 전)
    _, contact, projector = await _world(store, MINE[1:6])
    layer = await projector.rebuild("u", contact.id, now=NOW)
    assert layer is not None and layer.target is None and layer.entity_uuid is None
    assert len(layer.speech) == 2 and all(r.trigger is None for r in layer.registers)

    # 상대 노드 조회가 실패해도 층은 만든다
    async def broken(group_id: str, name: str) -> str | None:
        raise ConnectionError("neo4j down")

    store.find_entity_uuid = broken  # type: ignore[method-assign]
    assert (await projector.build("u", contact.id, now=NOW)).entity_uuid is None


@pytest.mark.anyio
async def test_rebuild_with_nothing_to_say_removes_the_layer() -> None:
    store = FakeGraphStore()
    contacts, contact, projector = await _world(store, [])
    assert await projector.rebuild("u", contact.id, now=NOW) is None and store.style_writes == 0

    # 설정만 있어도 층이 된다
    await contacts.save_persona("u", contact.id, default_persona("friend"), None)
    layer = await projector.rebuild("u", contact.id, now=NOW)
    assert layer is not None and layer.registers == () and layer.voice is None
    assert await projector.remove("u", contact.id) == 1
    assert await store.read_style_layer("u", str(contact.id)) is None
    assert await projector.remove("u", contact.id) == 0

    with pytest.raises(NotFoundError):
        await projector.rebuild("u", uuid4())
    with pytest.raises(NotFoundError):  # 다른 사용자의 상대는 없는 것과 같다
        await projector.rebuild("someone-else", contact.id)


@pytest.mark.anyio
async def test_failed_write_keeps_the_previous_layer_and_account_deletion_clears_it() -> None:
    store = _c3_graph()
    contacts, contact, projector = await _world(store, MINE[1:6])
    first = await projector.rebuild("u", contact.id, now=NOW)

    store.fail_style = True
    await contacts.save_persona("u", contact.id, default_persona("superior"), None)
    with pytest.raises(RuntimeError):
        await projector.rebuild("u", contact.id, now=NOW)
    assert await store.read_style_layer("u", str(contact.id)) == first

    await store.remove_group("u")  # 계정 삭제
    assert await store.read_style_layer("u", str(contact.id)) is None
