"""상대 주변 그래프 조회의 "목표 대 관찰" (`GET /v1/contacts/{id}/graph`의 `style`, knowledge-graph 11절).

보는 것
- 모양: 목표(설정의 축·호칭·버전), 말투·호칭 구간(한국 시간 날짜, 근거 일부, 계기), 말버릇, 차이.
- `register`와 같은 구간·같은 계기를 말한다. 저장된 층이 낡아 있어도 응답은 지금의 원본을 따른다.
- 층을 쓰는 쪽(`StyleLayerProjector.build`)과 내용이 같다 — 두 길이 갈라지면 여기서 걸린다.
- 그래프·플래그가 꺼져 있거나, 목표도 관찰도 없거나, 계산이 실패하면 `style` 없이 예전 응답 그대로다.

메모리 저장소 + FakeGraphStore (c3: 동기가 파트장이 된 대화). 서버는 `test_graph_style_sync._api`로 띄운다.
"""

from __future__ import annotations

import logging
from dataclasses import asdict, replace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.api.schemas import ContactStyleOut
from app.services import register_view as register_view_module
from app.services import style_view as style_view_module
from app.services.style_view import style_layer_view
from tests.test_graph_style_sync import HEADERS, _api, _settle
from tests.test_register_suggest import MINE, _c3_graph

OLD_FIELDS = ["enabled", "center_id", "nodes", "edges"]


def _contact(client: TestClient, mine: list[tuple[str, str, str]], *, persona: bool = True) -> str:
    """상대 '이서연'(동료)과 대화방 c3. 상대 id를 돌려준다."""
    contact = client.post(
        "/v1/contacts",
        json={"alias": "이서연", "relationship_type": "colleague", "use_default_persona": persona},
        headers=HEADERS,
    ).json()
    conv = client.post(
        "/v1/conversations",
        json={"contact_id": contact["id"], "title": "방", "source_key": "c3", "me_name": "김민수"},
        headers=HEADERS,
    ).json()
    if mine:
        messages = [{"id": key, "speaker": "me", "sent_at": at, "text": text} for key, at, text in mine]
        r = client.post(
            f"/v1/conversations/{conv['id']}/imports", json={"messages": messages}, headers=HEADERS
        )
        assert r.status_code in (200, 201, 202), r.text
    _settle(client)
    return contact["id"]


def _graph(client: TestClient, contact_id: str) -> dict:
    r = client.get(f"/v1/contacts/{contact_id}/graph", headers=HEADERS)
    assert r.status_code == 200, r.text
    return r.json()


def test_style_shows_target_next_to_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    with _api(monkeypatch, _c3_graph()) as client:
        body = _graph(client, _contact(client, MINE))

    assert list(body) == [*OLD_FIELDS, "register", "style"]  # 기존 필드는 그대로, 새 항목은 끝에
    style = body["style"]
    assert list(style) == ["target", "speech", "address", "voice", "gaps", "based_on_messages", "built_at"]
    # 목표: 상대를 만들 때 들어간 동료 기본 설정 (축·호칭·버전만 — 자유 입력은 없다)
    assert style["target"] == {
        "version": 1,
        "formality": 3,
        "friendliness": 4,
        "directness": 4,
        "length": "same",
        "emoji": "none",
        "address_term": None,
    }
    # 관찰: 반말 → 10/21부터 합쇼체. 날짜는 한국 시간, 계기는 바뀐 현재 구간에만
    assert style["speech"] == [
        {
            "value": "hae",
            "start": "2026-10-06",
            "end": "2026-10-21",
            "count": 4,
            "status": "previous",
            "message_ids": ["c3:m00", "c3:m02", "c3:m04", "c3:m06"],
            "trigger": None,
        },
        {
            "value": "hapsyo",
            "start": "2026-10-21",
            "end": None,
            "count": 3,
            "status": "confirmed",
            "message_ids": ["c3:m08", "c3:m10", "c3:m12"],
            "trigger": {"event": "파트장 발령", "at": "2026-10-17"},
        },
    ]
    # 호칭도 구간이다: '서연아' → 10/21부터 '서연 파트장님'(한 번뿐이라 후보)
    assert [(a["value"], a["start"], a["end"], a["count"], a["status"]) for a in style["address"]] == [
        ("서연아", "2026-10-07", "2026-10-21", 1, "previous"),
        ("서연 파트장님", "2026-10-21", None, 1, "candidate"),
    ]
    assert style["address"][-1]["message_ids"] == ["c3:m08"]
    assert all(a["trigger"] is None for a in style["address"])
    assert style["based_on_messages"] == 7
    assert style["voice"]["based_on"] == 7 and all(isinstance(t, str) for t in style["voice"]["traits"])
    # 차이: 설정에 호칭이 없는데 호칭을 썼다. 말투는 존댓말 쪽으로 같아(해요체·합쇼체) 차이가 아니다
    assert style["gaps"] == [
        {"kind": "address_missing", "observed": "서연 파트장님", "target": "", "count": 1}
    ]


def test_style_and_register_tell_the_same_segments_and_trigger(monkeypatch: pytest.MonkeyPatch) -> None:
    with _api(monkeypatch, _c3_graph()) as client:
        body = _graph(client, _contact(client, MINE))

    register, style = body["register"], body["style"]
    assert [{**s, "value": s["level"]} for s in register["segments"]] == [
        {**s, "level": s["value"]} for s in style["speech"]
    ]
    assert register["based_on_messages"] == style["based_on_messages"]
    assert register["address"]["term"] == style["address"][-1]["value"]


def test_style_matches_what_the_projector_would_write(monkeypatch: pytest.MonkeyPatch) -> None:
    """조회(요청 때 계산)와 층 쓰기(`build`)가 같은 내용을 낸다 — 계산한 시각만 다르다."""
    with _api(monkeypatch, _c3_graph()) as client:
        contact_id = _contact(client, MINE)
        style = _graph(client, contact_id)["style"]
        projector = client.app.state.container.style_projector  # type: ignore[attr-defined]
        layer = client.portal.call(projector.build, "user-a", UUID(contact_id))  # type: ignore[union-attr]

    written = ContactStyleOut.model_validate(asdict(style_layer_view(layer))).model_dump(mode="json")
    assert {**style, "built_at": None} == {**written, "built_at": None}


def test_style_follows_the_source_even_when_the_stored_layer_is_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    store = _c3_graph()
    with _api(monkeypatch, store) as client:
        contact_id = _contact(client, MINE)
        key = ("user-a", contact_id)
        # 동기화를 놓친 층: 옛 목표, 구간 없음
        store.styles[key] = replace(store.styles[key], registers=(), gaps=(), based_on_messages=0)
        saved = client.put(
            f"/v1/contacts/{contact_id}/persona",
            json={"settings": {"formality": 1, "address_term": "서연 파트장님"}, "expected_version": 1},
            headers=HEADERS,
        )
        assert saved.status_code == 200
        body = _graph(client, contact_id)  # 뒤에서 도는 다시 만들기를 기다리지 않고 바로 읽는다
        _settle(client)

    style = body["style"]
    assert (style["target"]["version"], style["target"]["formality"]) == (2, 1)
    assert [s["value"] for s in style["speech"]] == [s["level"] for s in body["register"]["segments"]]
    # 격식 1(반말)로 저장했는데 확정된 지금 말투는 합쇼체다. 호칭은 설정과 같아졌다
    assert style["gaps"] == [{"kind": "speech_side", "observed": "hapsyo", "target": "hae", "count": 3}]


def test_target_only_and_observation_only(monkeypatch: pytest.MonkeyPatch) -> None:
    with _api(monkeypatch, _c3_graph()) as client:
        target_only = _graph(client, _contact(client, []))
    assert "register" not in target_only  # 내 메시지가 없다
    style = target_only["style"]
    assert style["target"]["version"] == 1
    assert (style["speech"], style["address"], style["voice"], style["gaps"]) == ([], [], None, [])
    assert style["based_on_messages"] == 0

    with _api(monkeypatch, _c3_graph()) as client:
        observed_only = _graph(client, _contact(client, MINE, persona=False))
    style = observed_only["style"]
    assert style["target"] is None and len(style["speech"]) == 2
    assert style["gaps"] == []  # 목표가 없으면 견줄 것이 없다


def test_no_style_when_there_is_neither_target_nor_observation(monkeypatch: pytest.MonkeyPatch) -> None:
    with _api(monkeypatch, _c3_graph(entities={})) as client:
        body = _graph(client, _contact(client, [], persona=False))
    assert body == {"enabled": True, "center_id": None, "nodes": [], "edges": []}


def test_no_style_when_the_graph_or_the_flag_is_off(monkeypatch: pytest.MonkeyPatch) -> None:
    with _api(monkeypatch, _c3_graph()) as client:
        on = _graph(client, _contact(client, MINE))
    with _api(monkeypatch, _c3_graph(), graph_style_layer=False) as client:
        flag_off = _graph(client, _contact(client, MINE))
    # 플래그만 끈 서버: `style`만 빠지고 나머지는 값·순서까지 같다
    assert flag_off == {k: v for k, v in on.items() if k != "style"}

    monkeypatch.undo()
    with _api(monkeypatch, None) as client:
        graph_off = _graph(client, _contact(client, MINE))
    assert list(graph_off) == [*OLD_FIELDS, "register"] and graph_off["enabled"] is False


def test_style_failure_keeps_the_rest_and_logs_only_the_kind(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    with _api(monkeypatch, _c3_graph()) as client:
        contact_id = _contact(client, MINE)
        ok = _graph(client, contact_id)

        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("대화 원문이 섞인 오류 문장")

        monkeypatch.setattr(style_view_module, "voice_traits", boom)
        with caplog.at_level(logging.WARNING):
            body = _graph(client, contact_id)

    assert body == {k: v for k, v in ok.items() if k != "style"}  # `register`까지 그대로
    assert "RuntimeError" in caplog.text and "대화 원문" not in caplog.text


def test_observation_failure_drops_both_register_and_style(monkeypatch: pytest.MonkeyPatch) -> None:
    """관찰을 못 읽었는데 목표만 내보내면 "관찰 없음"으로 읽힌다 — 둘 다 빼고 예전 응답을 낸다."""
    with _api(monkeypatch, _c3_graph()) as client:
        contact_id = _contact(client, MINE)
        ok = _graph(client, contact_id)

        def boom(*args: object, **kwargs: object) -> None:
            raise RuntimeError("boom")

        monkeypatch.setattr(register_view_module, "build_profile", boom)
        body = _graph(client, contact_id)

    assert list(body) == OLD_FIELDS
    assert body == {k: v for k, v in ok.items() if k in OLD_FIELDS}


def test_style_comes_without_register_when_only_the_profile_flag_is_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`REGISTER_SUGGESTIONS=false`는 말투 간선만 끈다. 층은 자기 플래그(`GRAPH_STYLE_LAYER`)를 따른다."""
    with _api(monkeypatch, _c3_graph(), register_suggestions=False) as client:
        body = _graph(client, _contact(client, MINE))
    assert list(body) == [*OLD_FIELDS, "style"] and len(body["style"]["speech"]) == 2
