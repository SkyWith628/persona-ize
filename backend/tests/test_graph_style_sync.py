"""말투 층 동기화 (`services/style_sync.py`와 그것을 부르는 곳들) — Neo4j·LLM 없이.

원본(PostgreSQL의 메시지·설정)이 바뀌는 지점마다 본다:
- 변화 뒤 층이 맞게 바뀐다 (가져오기·그래프 수집·화자 고치기·설정 저장·이름 변경).
- 삭제 뒤 층에 흔적이 없다 (대화방·화자 제외·상대·계정) — 지운 대화의 호칭·메시지 id가 남지 않는다.
- 층 쓰기가 실패해도 본래 작업은 성공하고 낡은 층이 남지 않는다 (지우기도 실패하면 종류만 남긴다).
- 그래프·플래그가 꺼져 있으면 아무 일도 없다.

메모리 저장소 + FakeGraphStore. 대화는 c3(동기가 파트장이 된 대화, `test_register_suggest.py`)에
단체방에서 잘못 '나'로 넣은 화자(최유진) 두 건을 더한 것이다.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, fields
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.ai.embeddings import FakeEmbedder
from app.api import deps
from app.api.deps import build_style_sync
from app.core.config import Settings
from app.domain.contact import Contact
from app.domain.conversation import Conversation
from app.domain.persona import PersonaSettings, default_persona
from app.graph.ingest import GraphIngestService
from app.graph.style_layer import StyleLayer, StyleTrigger
from app.graph.style_projector import StyleLayerProjector
from app.main import create_app
from app.repositories.auth import InMemoryAuthRepo
from app.repositories.memory import InMemoryContactRepo, InMemoryConversationRepo, InMemoryRewriteRepo
from app.repositories.usage import InMemoryUsageRepo
from app.services.auth_service import AuthService
from app.services.contact_service import ContactService
from app.services.deletion_service import DeletionService
from app.services.import_service import ImportMessage, ImportPayload, ImportService
from app.services.style_sync import StyleLayerSync
from tests.test_graph import FakeGraphStore
from tests.test_register_suggest import MINE, PEER, _c3_graph, _t

pytestmark = pytest.mark.anyio

ROLES = {"김민수": "me", "이서연": "contact", "최유진": "me"}  # 최유진은 잘못 '나'로 넣은 다른 사람
C3 = [
    *[ImportMessage(id=key, speaker="김민수", sent_at=at, text=text) for key, at, text in MINE[1:6]],
    ImportMessage(id="s1", speaker="이서연", sent_at="2026-10-21T10:30:00+09:00", text="네 확인했습니다."),
]
YUJIN = [
    ImportMessage(
        id="y1", speaker="최유진", sent_at="2026-10-22T09:00:00+09:00", text="서연 책임님, 회의실 잡았습니다."
    ),
    ImportMessage(
        id="y2", speaker="최유진", sent_at="2026-10-22T09:05:00+09:00", text="서연 책임님, 자료도 올렸습니다."
    ),
]
# 다른 대화방(c7)에서 같은 상대에게 보낸 내 메시지 — c3를 지워도 남아야 하는 것
C7 = [
    ImportMessage(id="k1", speaker="me", sent_at="2026-10-24T09:00:00+09:00", text="일정 공유드립니다."),
    ImportMessage(id="k2", speaker="me", sent_at="2026-10-24T09:10:00+09:00", text="내일 뵙겠습니다."),
]


@dataclass
class World:
    user: str
    store: FakeGraphStore
    contacts: InMemoryContactRepo
    conversations: InMemoryConversationRepo
    sync: StyleLayerSync | None
    ingest: GraphIngestService | None
    svc: ImportService
    deletion: DeletionService
    contact_service: ContactService
    contact: Contact
    auth: InMemoryAuthRepo

    def layer(self, contact: Contact | None = None) -> StyleLayer | None:
        return self.store.styles.get((self.user, str((contact or self.contact).id)))  # type: ignore[return-value]

    async def room(self, key: str, messages: list[ImportMessage]) -> Conversation:
        conv = await self.svc.create_conversation(
            self.user, self.contact.id, "방", "json", key, me_name="김민수"
        )
        job = await self.svc.import_messages(
            self.user, conv.id, ImportPayload(speaker_map=ROLES, messages=messages)
        )
        assert job.status == "completed"
        return conv

    async def my_ids(self) -> set[str]:
        """지금 DB에 있는 내 메시지의 id (`c3:m08` 꼴) — 층의 근거는 이 안에 있어야 한다."""
        out: set[str] = set()
        for conv in await self.conversations.list(self.user, self.contact.id):
            for m in await self.conversations.list_messages(self.user, conv.id):
                if m.speaker_role == "me":
                    out.add(f"{conv.source_key}:{m.source_key}")
        return out


async def _world(
    store: FakeGraphStore | None = None,
    *,
    synced: bool = True,
    graph_mode: str = "off",
    user: str = "u",
    auth: InMemoryAuthRepo | None = None,
) -> World:
    store = store if store is not None else FakeGraphStore()
    contacts, conversations = InMemoryContactRepo(), InMemoryConversationRepo()
    ingest = GraphIngestService(store, conversations, contacts) if graph_mode != "off" else None
    settings = Settings(_env_file=None, graph_style_layer=synced)  # type: ignore[call-arg]
    _, sync = build_style_sync(settings, store, ingest, contacts, conversations)  # 서버와 같은 배선
    svc = ImportService(
        contacts,
        conversations,
        FakeEmbedder(dim=32),
        graph_ingest=ingest,
        graph_mode=graph_mode,  # type: ignore[arg-type]
        style_sync=sync,
    )
    auth = auth or InMemoryAuthRepo()
    deletion = DeletionService(
        contacts, conversations, InMemoryRewriteRepo(), svc, InMemoryUsageRepo(), auth, store, style_sync=sync
    )
    contact = await contacts.create(user, "이서연", "colleague")
    return World(
        user,
        store,
        contacts,
        conversations,
        sync,
        ingest,
        svc,
        deletion,
        ContactService(contacts, sync),
        contact,
        auth,
    )


def _evidence(layer: StyleLayer | None) -> set[str]:
    return {mid for r in (layer.registers if layer else ()) for mid in r.message_ids}


def _addresses(layer: StyleLayer | None) -> list[str]:
    return [r.value for r in (layer.address if layer else ())]


# ── 가져오기 ───────────────────────────────────────────────────────────────────────────────────
async def test_import_builds_the_layer_and_a_later_import_changes_it() -> None:
    w = await _world()
    assert w.layer() is None
    await w.room("c3", C3)

    first = w.layer()
    assert first is not None and first.target is None and first.based_on_messages == 5
    assert [(r.value, r.count, r.status) for r in first.speech] == [
        ("hae", 3, "previous"),
        ("hapsyo", 2, "confirmed"),
    ]
    assert _addresses(first) == ["서연아", "서연 파트장님"]
    assert _evidence(first) <= await w.my_ids()

    await w.room("c7", C7)
    second = w.layer()
    assert second is not None and second.based_on_messages == 7
    assert {"c7:k1", "c7:k2"} <= _evidence(second) <= await w.my_ids()
    assert len(w.store.styles) == 1  # 고쳐 쓰지 않고 통째로 바꾼다 — 상대당 층 하나


async def test_import_succeeds_and_leaves_no_stale_layer_when_the_layer_write_fails() -> None:
    w = await _world()
    await w.room("c3", C3)
    assert w.layer() is not None

    w.store.fail_style = True
    await w.room("c7", C7)  # 가져오기는 completed (room이 확인한다)
    assert w.layer() is None  # 새 메시지를 모르는 옛 층을 남기지 않는다
    assert len(await w.my_ids()) == 7

    w.store.fail_style = False
    assert await w.sync.refresh(w.user, w.contact.id) is None  # 다음 동기화(또는 스크립트)가 메운다
    assert w.layer() is not None and w.layer().based_on_messages == 7


# ── 그래프 수집 ────────────────────────────────────────────────────────────────────────────────
class LateGraph(FakeGraphStore):
    """상대 노드가 첫 에피소드를 넣은 뒤에야 생기는 그래프 (실제 수집과 같은 순서)."""

    async def add_episode(self, **kwargs: Any) -> None:
        await super().add_episode(**kwargs)
        self.entities = {"이서연": PEER}


def _late_graph() -> LateGraph:
    base = _c3_graph()
    return LateGraph(**{**{f.name: getattr(base, f.name) for f in fields(base)}, "entities": {}})


async def test_layer_gains_the_trigger_once_the_graph_ingest_has_run() -> None:
    w = await _world(_late_graph(), graph_mode="sync")
    seen: list[StyleLayer | None] = []
    refresh = w.sync.refresh_many

    async def spy(user_id: str, contact_ids: set) -> None:  # noqa: ANN001
        seen.append(w.layer())  # 수집이 끝난 순간, 다시 만들기 전의 층
        await refresh(user_id, contact_ids)

    w.ingest.on_graph_changed = spy
    await w.room("c3", C3)

    # 가져오기 직후의 층: 사건 그래프에 상대가 없어 계기도 연결도 없다
    assert len(seen) == 1 and seen[0] is not None
    assert seen[0].entity_uuid is None and all(r.trigger is None for r in seen[0].registers)
    # 수집이 끝난 뒤: 상대 노드와 이어지고, 말투가 바뀐 구간에 계기 사건이 붙는다
    layer = w.layer()
    assert layer is not None and layer.entity_uuid == PEER
    assert layer.speech[1].trigger == StyleTrigger("ev-promo", "파트장 발령", _t(17, 17, 40))
    assert w.store.style_writes == 2 and len(w.store.added) == 6


async def test_ingest_that_stops_midway_still_refreshes_and_a_hook_failure_does_not_fail_the_ingest() -> None:
    w = await _world(_late_graph(), graph_mode="sync")
    w.store.fail_on = "c3:m08"  # 넷째 에피소드에서 멈춘다
    await w.room("c3", C3)
    assert len(w.store.added) == 3 and w.layer().entity_uuid == PEER  # 들어간 만큼은 층에 반영된다

    async def broken(user_id: str, contact_ids: set) -> None:  # noqa: ANN001
        raise RuntimeError("boom")

    w.store.fail_on = None
    w.ingest.on_graph_changed = broken
    assert await w.ingest.ingest_user(w.user) == 3  # 뒤따르는 일의 실패가 수집 결과를 바꾸지 않는다


async def test_resetting_the_whole_graph_brings_every_layer_back() -> None:
    w = await _world(graph_mode="sync")
    await w.room("c3", C3)
    quiet = await w.contacts.create(w.user, "준호", "family")  # 대화는 없고 설정만 있는 상대
    await w.contact_service.save_persona(w.user, quiet.id, default_persona("family"), 0)
    await w.sync.wait_tasks()
    assert w.layer() is not None and w.layer(quiet) is not None

    await w.ingest.reset(w.user)  # remove_group — 층도 함께 지워진다
    assert w.layer() is not None and w.layer(quiet) is not None
    assert w.layer(quiet).target is not None


# ── 대화방 삭제 ────────────────────────────────────────────────────────────────────────────────
async def test_deleted_conversation_leaves_no_address_or_message_id_in_the_layer() -> None:
    w = await _world(graph_mode="sync")
    c3 = await w.room("c3", C3)
    await w.room("c7", C7)
    assert "서연 파트장님" in _addresses(w.layer()) and any(i.startswith("c3:") for i in _evidence(w.layer()))

    deleted = await w.svc.delete_conversation(w.user, c3.id)
    assert (deleted.messages, deleted.graph_error) == (6, None)
    layer = w.layer()
    assert layer is not None and layer.based_on_messages == 2
    assert _addresses(layer) == []  # c3에서 온 호칭('서연아', '서연 파트장님')이 없다
    assert _evidence(layer) == {"c7:k1", "c7:k2"}
    assert "c3:" not in repr(layer) and "서연아" not in repr(layer) and "파트장" not in repr(layer)


async def test_deleting_the_last_conversation_removes_the_layer_or_keeps_only_the_target() -> None:
    w = await _world()
    c3 = await w.room("c3", C3)
    await w.svc.delete_conversation(w.user, c3.id)
    assert w.layer() is None and w.store.styles == {}  # 목표도 관찰도 없다 — 층이 없다

    c3 = await w.room("c3", C3)
    await w.contact_service.save_persona(w.user, w.contact.id, PersonaSettings(formality=4), 0)
    await w.sync.wait_tasks()
    await w.svc.delete_conversation(w.user, c3.id)
    layer = w.layer()
    assert layer is not None and layer.target is not None and layer.target.formality == 4
    assert (layer.registers, layer.voice, layer.gaps, layer.based_on_messages) == ((), None, (), 0)


async def test_conversation_deletion_succeeds_without_a_stale_layer_when_the_layer_write_fails() -> None:
    w = await _world()
    c3 = await w.room("c3", C3)
    await w.room("c7", C7)

    w.store.fail_style = True
    deleted = await w.svc.delete_conversation(w.user, c3.id)
    # 다시 만들지 못했다 — 낡은 층을 지우는 쪽으로 물러난다. 삭제는 성공이고 오류로 남기지 않는다
    assert (deleted.messages, deleted.graph_error) == (6, None)
    assert w.layer() is None
    assert [c.source_key for c in await w.conversations.list(w.user)] == ["c7"]


async def test_conversation_deletion_reports_only_the_kind_when_the_layer_cannot_even_be_removed() -> None:
    w = await _world()
    c3 = await w.room("c3", C3)
    w.store.fail_style = w.store.fail_style_remove = True

    deleted = await w.svc.delete_conversation(w.user, c3.id)
    assert deleted.messages == 6 and await w.conversations.list(w.user) == []  # DB는 지워졌다
    assert deleted.graph_error == "ConnectionError"  # 종류만 — 예외 문장('neo4j down')은 없다


# ── 화자 고치기 ────────────────────────────────────────────────────────────────────────────────
async def test_excluding_a_speaker_removes_their_messages_from_the_layer() -> None:
    w = await _world()
    c3 = await w.room("c3", [*C3, *YUJIN])
    before = w.layer()
    assert "서연 책임님" in _addresses(before) and {"c3:y1", "c3:y2"} <= _evidence(before)

    change = await w.svc.set_speaker_roles(w.user, c3.id, {"최유진": "skip"})
    assert change.changed and change.messages_removed == 2
    after = w.layer()
    assert after is not None and after.based_on_messages == 5
    assert "서연 책임님" not in _addresses(after) and "책임" not in repr(after)
    assert not {"c3:y1", "c3:y2"} & _evidence(after) and _evidence(after) <= await w.my_ids()


async def test_reassigning_a_speaker_and_swapping_the_room_rebuild_the_layer() -> None:
    w = await _world()
    c3 = await w.room("c3", [*C3, *YUJIN])

    await w.svc.set_speaker_roles(w.user, c3.id, {"최유진": "contact"})  # 지우지 않고 상대로 돌린다
    layer = w.layer()
    assert "서연 책임님" not in _addresses(layer) and _evidence(layer) <= await w.my_ids()
    assert layer.based_on_messages == 5

    # 방 전체 맞바꾸기: 내 말이던 것이 전부 상대 말이 된다 — 층의 근거도 전부 바뀐다
    anchor = next(m for m in await w.conversations.list_messages(w.user, c3.id) if m.source_key == "s1")
    change = await w.svc.set_speaker_role(w.user, c3.id, anchor.id, "me")
    assert change.changed and change.my_messages == 3
    swapped = w.layer()
    assert swapped is not None and swapped.based_on_messages == 3
    assert _evidence(swapped) <= {"c3:s1", "c3:y1", "c3:y2"} and "서연아" not in repr(swapped)


async def test_speaker_change_succeeds_without_a_stale_layer_when_the_layer_write_fails() -> None:
    w = await _world()
    c3 = await w.room("c3", [*C3, *YUJIN])
    w.store.fail_style = True
    change = await w.svc.set_speaker_roles(w.user, c3.id, {"최유진": "skip"})
    assert change.changed and change.job is not None and change.job.status == "completed"
    assert w.layer() is None


# ── 설정 저장·이름 변경 ────────────────────────────────────────────────────────────────────────
async def test_saving_the_persona_and_renaming_the_contact_rebuild_the_layer_in_the_background() -> None:
    w = await _world()
    await w.room("c3", C3)
    assert w.layer().target is None

    saved = await w.contact_service.save_persona(
        w.user, w.contact.id, PersonaSettings(formality=1, address_term="파트장님"), 0
    )
    assert saved.version == 1 and len(w.sync.background_tasks) == 1  # 저장은 층을 기다리지 않는다
    await w.sync.wait_tasks()
    layer = w.layer()
    assert layer.target is not None and (layer.target.version, layer.target.formality) == (1, 1)
    assert [g.kind for g in layer.gaps] == ["speech_side"]  # 반말 설정인데 요즘은 합쇼체다

    await w.contact_service.save_persona(w.user, w.contact.id, PersonaSettings(formality=4), 1)
    renamed = await w.contact_service.update(w.user, w.contact.id, alias="이서연 파트장")
    await w.sync.wait_tasks()
    layer = w.layer()
    assert renamed.alias == "이서연 파트장" and layer.name == "이서연 파트장"
    assert layer.target.version == 2 and len(w.store.styles) == 1


async def test_persona_save_succeeds_without_a_stale_layer_when_the_layer_write_fails() -> None:
    w = await _world()
    await w.room("c3", C3)
    w.store.fail_style = True
    saved = await w.contact_service.save_persona(w.user, w.contact.id, default_persona("colleague"), 0)
    await w.sync.wait_tasks()
    assert saved.version == 1 and (await w.contacts.latest_persona(w.user, w.contact.id)).version == 1
    assert w.layer() is None  # 옛 설정을 목표로 든 층을 남기지 않는다

    w.store.fail_style_remove = True  # 지우기까지 실패해도 저장은 성공이고 태스크는 조용히 끝난다
    assert (await w.contact_service.update(w.user, w.contact.id, alias="서연")).alias == "서연"
    await w.sync.wait_tasks()
    assert w.sync.background_tasks == set()


# ── 상대·계정 삭제 ─────────────────────────────────────────────────────────────────────────────
async def test_deleted_contact_has_no_layer_and_other_contacts_keep_theirs() -> None:
    w = await _world(graph_mode="sync")
    await w.room("c3", C3)
    other = await w.contacts.create(w.user, "준호", "family")
    await w.contact_service.save_persona(w.user, other.id, default_persona("family"), 0)
    await w.sync.wait_tasks()
    writes = w.store.style_writes

    deleted = await w.deletion.delete_contact(w.user, w.contact.id)
    assert (deleted.conversations, deleted.messages, deleted.graph_errors) == (1, 6, [])
    assert w.layer() is None and list(w.store.styles) == [(w.user, str(other.id))]
    assert w.store.style_writes == writes  # 대화방마다 다시 만들지 않고 끝에 한 번 지운다

    # 그 사이 뒤에서 돌던 다시 만들기가 늦게 와도 층을 되살리지 않는다 (상대가 없다 → 지운다)
    assert await w.sync.refresh(w.user, w.contact.id) is None
    assert w.layer() is None


async def test_contact_deletion_reports_only_the_kind_when_the_layer_cannot_be_removed() -> None:
    w = await _world()
    await w.room("c3", C3)
    w.store.fail_style_remove = True
    deleted = await w.deletion.delete_contact(w.user, w.contact.id)
    assert deleted.messages == 6 and await w.contacts.list(w.user) == []  # DB는 지워졌다
    assert deleted.graph_errors == ["style_layer: ConnectionError"]


async def test_account_deletion_clears_every_layer_with_the_group() -> None:
    auth = InMemoryAuthRepo()
    settings = Settings(_env_file=None, llm_provider="fake", embedding_provider="fake")  # type: ignore[call-arg]
    account = await AuthService(settings, auth).create_account("deleter", "long-enough-pw")
    w = await _world(graph_mode="sync", user=str(account.id), auth=auth)
    await w.room("c3", C3)
    stranger = ("someone-else", "x")
    w.store.styles[stranger] = w.layer()  # 다른 사용자의 층은 남는다
    writes = w.store.style_writes

    result = await w.deletion.delete_account_as_admin(account.id)
    assert (result.contacts, result.graph_error) == (1, None)
    assert list(w.store.styles) == [stranger] and w.store.style_writes == writes


# ── 꺼져 있을 때 ───────────────────────────────────────────────────────────────────────────────
async def test_nothing_happens_when_the_flag_is_off() -> None:
    w = await _world(_c3_graph(), synced=False, graph_mode="sync")
    assert w.sync is None and w.ingest.on_graph_changed is None
    c3 = await w.room("c3", [*C3, *YUJIN])
    await w.contact_service.save_persona(w.user, w.contact.id, default_persona("colleague"), 0)
    await w.contact_service.update(w.user, w.contact.id, alias="서연")
    await w.svc.set_speaker_roles(w.user, c3.id, {"최유진": "skip"})
    await w.ingest.reset(w.user)
    await w.svc.delete_conversation(w.user, c3.id)
    await w.deletion.delete_contact(w.user, w.contact.id)
    assert w.store.styles == {} and w.store.style_writes == 0


def test_style_sync_is_built_only_with_a_graph_and_the_flag() -> None:
    contacts, conversations = InMemoryContactRepo(), InMemoryConversationRepo()
    on = Settings(_env_file=None)  # type: ignore[call-arg]
    off = Settings(_env_file=None, graph_style_layer=False)  # type: ignore[call-arg]
    store = FakeGraphStore()
    ingest = GraphIngestService(store, conversations, contacts)

    assert on.graph_style_layer is True
    assert build_style_sync(on, None, None, contacts, conversations) == (None, None)  # 그래프 없음
    assert build_style_sync(off, store, ingest, contacts, conversations) == (None, None)
    assert ingest.on_graph_changed is None
    projector, sync = build_style_sync(on, store, ingest, contacts, conversations)
    assert isinstance(projector, StyleLayerProjector) and sync.projector is projector
    assert ingest.on_graph_changed == sync.refresh_many


# ── 서버 배선 (API) ────────────────────────────────────────────────────────────────────────────
HEADERS = {"X-User-Id": "user-a"}


def _api(monkeypatch: pytest.MonkeyPatch, store: FakeGraphStore | None, **overrides: object) -> TestClient:
    """그래프가 켜진 서버를 Neo4j 없이 띄운다 (`deps._build_graph`만 가짜 저장소로 바꾼다)."""
    if store is not None:

        def fake_graph(settings, embedder, contacts, conversations):  # noqa: ANN001, ANN202
            return store, GraphIngestService(store, conversations, contacts), None

        monkeypatch.setattr(deps, "_build_graph", fake_graph)
    settings = Settings(_env_file=None, llm_provider="fake", embedding_provider="fake", **overrides)  # type: ignore[arg-type]
    return TestClient(create_app(settings))


def _api_contact(client: TestClient) -> tuple[str, str]:
    contact = client.post(
        "/v1/contacts",
        json={"alias": "이서연", "relationship_type": "colleague", "use_default_persona": True},
        headers=HEADERS,
    ).json()
    conv = client.post(
        "/v1/conversations",
        json={"contact_id": contact["id"], "title": "방", "source_key": "c3", "me_name": "김민수"},
        headers=HEADERS,
    ).json()
    body = {
        "speaker_map": ROLES,
        "messages": [m.model_dump(mode="json") for m in C3],
    }
    r = client.post(f"/v1/conversations/{conv['id']}/imports", json=body, headers=HEADERS)
    assert r.status_code in (200, 201, 202), r.text
    return contact["id"], conv["id"]


def _settle(client: TestClient) -> None:
    """뒤에서 도는 묶음 생성·그래프 수집·말투 층 다시 만들기를 끝까지 기다린다."""
    state = client.app.state.container  # type: ignore[attr-defined]

    async def wait() -> None:
        await state.import_service.wait_graph_tasks()
        if state.style_sync is not None:
            await state.style_sync.wait_tasks()

    client.portal.call(wait)  # type: ignore[union-attr]


def test_api_keeps_the_layer_in_step_and_deletion_leaves_no_trace(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _c3_graph()
    with _api(monkeypatch, store) as client:
        state = client.app.state.container  # type: ignore[attr-defined]
        assert state.style_projector is not None and state.style_sync is not None
        contact_id, conv_id = _api_contact(client)
        _settle(client)
        key = ("user-a", contact_id)
        layer = store.styles[key]
        # 상대를 만들 때의 기본 설정이 목표로, 가져온 메시지가 관찰로 들어 있다
        assert layer.target is not None and layer.target.version == 1 and layer.based_on_messages == 5
        assert layer.entity_uuid == PEER and layer.speech[1].trigger is not None

        saved = client.put(
            f"/v1/contacts/{contact_id}/persona",
            json={"settings": {"formality": 1}, "expected_version": 1},
            headers=HEADERS,
        )
        assert saved.status_code == 200 and list(saved.json()) == [
            "contact_id",
            "version",
            "settings",
            "created_at",
        ]
        renamed = client.patch(f"/v1/contacts/{contact_id}", json={"alias": "서연"}, headers=HEADERS)
        assert renamed.status_code == 200
        _settle(client)
        layer = store.styles[key]
        assert (layer.target.version, layer.target.formality, layer.name) == (2, 1, "서연")

        deleted = client.delete(f"/v1/conversations/{conv_id}", headers=HEADERS)
        assert deleted.status_code == 200 and deleted.json()["graph_error"] is None
        layer = store.styles[key]  # 설정은 남아 있으므로 목표만 든 층이 된다
        assert layer.registers == () and layer.voice is None and "c3:" not in repr(layer)

        gone = client.delete(f"/v1/contacts/{contact_id}", headers=HEADERS)
        assert gone.status_code == 200 and gone.json()["graph_errors"] == []
        assert store.styles == {}


def test_api_requests_succeed_when_every_layer_operation_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _c3_graph(fail_style=True, fail_style_remove=True)
    with _api(monkeypatch, store) as client:
        contact_id, conv_id = _api_contact(client)
        put = client.put(
            f"/v1/contacts/{contact_id}/persona",
            json={"settings": {"formality": 2}, "expected_version": 1},
            headers=HEADERS,
        )
        assert put.status_code == 200
        _settle(client)
        deleted = client.delete(f"/v1/conversations/{conv_id}", headers=HEADERS)
        assert deleted.status_code == 200 and deleted.json()["graph_error"] == "ConnectionError"
        gone = client.delete(f"/v1/contacts/{contact_id}", headers=HEADERS)
        assert gone.status_code == 200
        assert gone.json()["graph_errors"] == ["style_layer: ConnectionError"]
        assert store.styles == {} and store.style_writes == 0


def test_api_does_nothing_when_the_graph_or_the_flag_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    store = _c3_graph()
    for graph, overrides in ((store, {"graph_style_layer": False}), (None, {})):
        with _api(monkeypatch, graph, **overrides) as client:
            state = client.app.state.container  # type: ignore[attr-defined]
            assert state.style_projector is None and state.style_sync is None
            contact_id, conv_id = _api_contact(client)
            _settle(client)
            assert client.delete(f"/v1/conversations/{conv_id}", headers=HEADERS).status_code == 200
            assert client.delete(f"/v1/contacts/{contact_id}", headers=HEADERS).status_code == 200
        monkeypatch.undo()
    assert store.styles == {} and store.style_writes == 0


# ── 종료 ───────────────────────────────────────────────────────────────────────────────────────
async def test_shutdown_waits_for_a_scheduled_rebuild_and_cuts_one_that_hangs() -> None:
    w = await _world()
    await w.room("c3", C3)
    await w.contact_service.save_persona(w.user, w.contact.id, default_persona("colleague"), 0)
    assert await w.svc.shutdown(5.0) == 0  # 기다려 주는 동안 끝났다
    assert w.layer().target is not None

    gate = asyncio.Event()
    replace = w.store.replace_style_layer

    async def stuck(group_id: str, layer: StyleLayer) -> None:
        await gate.wait()
        await replace(group_id, layer)

    w.store.replace_style_layer = stuck  # type: ignore[method-assign]
    await w.contact_service.save_persona(w.user, w.contact.id, PersonaSettings(formality=5), 1)
    assert await w.svc.shutdown(0.05) == 1  # 대기 시간을 넘기면 끊는다 — 서버 종료를 붙잡지 않는다
    await asyncio.sleep(0)
    assert w.sync.background_tasks == set()


# ── scripts/style_layer.py (놓친 동기화 메우기) ────────────────────────────────────────────────
def _script():  # noqa: ANN202
    """`scripts/style_layer.py`를 모듈로 읽는다 (저장소 루트의 scripts는 패키지가 아니다)."""
    import importlib.util
    from pathlib import Path

    path = Path(__file__).resolve().parents[2] / "scripts" / "style_layer.py"
    if not path.is_file():
        pytest.skip("scripts/style_layer.py가 없는 설치입니다 (backend만 복사한 이미지).")
    spec = importlib.util.spec_from_file_location("pz_style_layer_script", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _script_state(w: World, *, graph: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        graph_enabled=graph,
        graph_store=w.store,
        contacts=w.contacts,
        conversations=w.conversations,
        auth=w.auth,
        style_sync=w.sync,
        style_projector=w.sync.projector if w.sync is not None else None,
    )


async def test_script_rebuilds_what_a_crashed_server_missed() -> None:
    script = _script()
    w = await _world()
    await w.room("c3", C3)
    quiet = await w.contacts.create(w.user, "준호", "family")
    # 서버가 죽어 놓친 동기화: 설정은 저장됐는데 층은 옛것이고, 한 상대는 층이 통째로 없다
    await w.contacts.save_persona(w.user, w.contact.id, PersonaSettings(formality=4), 0)
    await w.contacts.save_persona(w.user, quiet.id, default_persona("family"), 0)
    assert w.layer().target is None and w.layer(quiet) is None
    stale, writes = w.layer(), w.store.style_writes
    lines: list[str] = []

    dry = script.parse_args(["--user", w.user, "--dry-run"])
    assert await script.process(_script_state(w), dry, lines.append) == 0
    assert w.layer() is stale and w.store.style_writes == writes  # 계산만 했다
    assert any("이서연: 목표 v1, 내 메시지 5건, 말투 구간 2, 호칭 구간 2" in line for line in lines)
    assert not any("서연아" in line or "파트장" in line for line in lines)  # 요약은 건수만

    assert await script.process(_script_state(w), script.parse_args(["--user", w.user]), lines.append) == 0
    assert w.layer().target.formality == 4 and w.layer(quiet).target is not None
    assert lines[-1] == "다시 쓴 층 2개, 실패 0건."

    # 한 상대만 / 없는 상대 / 그래프가 꺼진 설정
    one = script.parse_args(["--user", w.user, "--contact", "준호"])
    assert await script.process(_script_state(w), one, lines.append) == 0
    assert lines[-1] == "다시 쓴 층 1개, 실패 0건."
    nobody = script.parse_args(["--user", w.user, "--contact", "없는 사람"])
    assert await script.process(_script_state(w), nobody, lines.append) == 2
    assert await script.process(_script_state(w, graph=False), dry, lines.append) == 2


async def test_script_removes_a_layer_it_cannot_rebuild_and_can_clear_layers() -> None:
    script = _script()
    w = await _world()
    await w.room("c3", C3)
    lines: list[str] = []

    w.store.fail_style = True
    assert await script.process(_script_state(w), script.parse_args(["--user", w.user]), lines.append) == 1
    assert w.layer() is None and "RuntimeError" in lines[-2] and "boom" not in "".join(lines)
    w.store.fail_style = False

    # 층 지우기가 실패한 채 지워진 상대: 상대 id로 남은 층을 지운다
    w.store.fail_style_remove = True
    assert (await w.deletion.delete_contact(w.user, w.contact.id)).graph_errors != []
    w.store.fail_style_remove = False
    w.store.styles[(w.user, str(w.contact.id))] = object()  # 남아 있던 층
    orphan = script.parse_args(["--user", w.user, "--contact", str(w.contact.id), "--remove"])
    assert await script.process(_script_state(w), orphan, lines.append) == 0
    assert w.store.styles == {}

    # 플래그가 꺼진 서버: 다시 만들기는 거절하고(낡은 채 남는다), 계산과 지우기는 된다
    off = await _world(synced=False)
    await off.room("c3", C3)
    off.store.styles[(off.user, str(off.contact.id))] = object()  # 켜져 있던 때의 층
    assert await script.process(_script_state(off), script.parse_args(["--user", "u"]), lines.append) == 2
    assert "GRAPH_STYLE_LAYER=false" in lines[-1] and off.store.style_writes == 0
    assert (
        await script.process(_script_state(off), script.parse_args(["--user", "u", "--dry-run"]), print) == 0
    )
    assert (
        await script.process(_script_state(off), script.parse_args(["--user", "u", "--remove"]), print) == 0
    )
    assert off.store.styles == {}
