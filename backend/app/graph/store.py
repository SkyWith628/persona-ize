"""그래프 접근 Protocol과 Graphiti 구현. 수집·검색 코드는 Graphiti 객체를 직접 만지지 않는다.

테스트는 `FakeGraphStore`(tests)를 꽂아 Neo4j·LLM 없이 수집 순서·필터 규칙을 확인한다.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any, Protocol
from uuid import uuid4

from app.ai.register_gap import Gap
from app.graph.schema import EDGE_TYPE_MAP, EDGE_TYPES, ENTITY_TYPES, EXTRACTION_INSTRUCTIONS
from app.graph.style_layer import StyleLayer, StyleRegister, StyleTarget, StyleTrigger, StyleVoice

if TYPE_CHECKING:
    from graphiti_core import Graphiti


@dataclass(frozen=True)
class GraphEdgeHit:
    """검색 결과 엣지 하나 (사실 문장 + 시간 + 출처 에피소드)."""

    uuid: str
    name: str
    fact: str
    valid_at: datetime | None
    invalid_at: datetime | None
    episode_uuids: list[str] = field(default_factory=list)
    source_node_uuid: str = ""
    target_node_uuid: str = ""


@dataclass(frozen=True)
class EventInfo:
    """Event 노드의 추출 속성 (schema.Event). 재정렬 가중치에 쓴다."""

    uuid: str
    event_type: str | None  # request·refusal·apology·schedule·promise·conflict·status·other
    importance: int | None  # 1~10, 모델이 안 채우면 None


@dataclass(frozen=True)
class EpisodeRef:
    uuid: str
    name: str  # `c1:m03` — 수집 때 넣은 이름
    valid_at: datetime | None  # 메시지 발화 시각(reference_time)


@dataclass(frozen=True)
class GraphNodeInfo:
    """화면에 보여 줄 엔티티 노드 하나."""

    uuid: str
    name: str
    kind: str  # person | event | other
    summary: str
    event_type: str | None = None
    importance: int | None = None


@dataclass(frozen=True)
class GraphNeighborhood:
    """한 노드 주변: 그 노드와 그 노드가 관여한 사건에 닿은 사실(엣지)과 양 끝 노드."""

    nodes: list[GraphNodeInfo] = field(default_factory=list)
    edges: list[GraphEdgeHit] = field(default_factory=list)


@dataclass(frozen=True)
class RelationshipFact:
    """source → target 방향의 Relationship 사실 하나와 추출기가 채운 속성 (`schema.Relationship`).

    시각이 둘이다. `valid_at`은 모델이 정한 값이라 틀릴 수 있다 — 로컬 그래프 105건 중 13건이 근거 메시지
    시각보다 정확히 9시간 늦었다(한국 시간을 UTC로 적음, docs/knowledge-graph.md 10절). `observed_at`은
    근거 에피소드의 발화 시각(수집 코드가 넣은 값) 중 가장 이른 것이라 믿을 수 있다. 순서·날짜를 따질 때는
    `observed_at`을 먼저 쓴다.
    """

    uuid: str
    fact: str
    valid_at: datetime | None
    speech_style: str | None = None  # 반말 | 존댓말 | 혼용
    address_term: str | None = None  # source가 target을 직접 부른 말
    hierarchy: str | None = None  # target_higher | target_lower | equal
    observed_at: datetime | None = None  # 근거 메시지 중 가장 이른 발화 시각. 근거를 못 찾으면 None


class GraphStore(Protocol):
    async def prepare(self) -> None:
        """인덱스·제약 생성. 여러 번 불러도 된다."""
        ...

    async def add_episode(
        self, *, name: str, body: str, reference_time: datetime, group_id: str, source_description: str
    ) -> None: ...

    async def search(
        self, query: str, group_id: str, center_node_uuid: str | None, limit: int
    ) -> list[GraphEdgeHit]: ...

    async def find_entity_uuid(self, group_id: str, name: str) -> str | None:
        """이름이 정확히 같은 엔티티 노드 하나 (상대 노드를 검색 중심으로 쓰기 위해)."""
        ...

    async def event_neighbors(self, group_id: str, node_uuid: str) -> set[str]:
        """이 노드와 엣지로 이어진 Event 노드들의 uuid (상대가 관여한 사건)."""
        ...

    async def event_info(self, group_id: str, uuids: set[str]) -> dict[str, EventInfo]:
        """uuid 중 Event 노드인 것들의 event_type·importance. Person 노드는 결과에 없다."""
        ...

    async def episode_refs(self, uuids: set[str]) -> dict[str, EpisodeRef]: ...

    async def neighborhood(self, group_id: str, node_uuid: str) -> GraphNeighborhood:
        """이 노드, 또는 이 노드와 이어진 Event 노드에 닿은 엣지 전부와 그 양 끝 노드.

        검색기(`GraphContextRetriever`)가 상대의 사실로 인정하는 범위와 같다. 무효화된 사실도 포함한다.
        """
        ...

    async def relationship_facts(
        self, group_id: str, source_uuid: str, target_uuid: str
    ) -> list[RelationshipFact]:
        """source → target 방향의 Relationship 사실 전부 (무효화된 것 포함, 순서 없음).

        페르소나 갱신 제안(`persona_signals`)이 말투·호칭의 시간 순 변화를 읽는 데 쓴다. 사실마다
        `observed_at`(근거 에피소드 중 가장 이른 발화 시각)을 채운다 — 근거 에피소드가 없으면 None.
        """
        ...

    async def remove_episodes(self, group_id: str, names: list[str]) -> int:
        """이름(`c1:m03`)으로 에피소드를 찾아 지운다.

        그 에피소드만이 근거인 엣지·노드도 함께. 지운 수를 돌려준다.
        """
        ...

    async def remove_group(self, group_id: str) -> int:
        """사용자 그래프 전체 삭제 (계정 삭제). 지운 노드 수. 말투 층도 함께 지운다."""
        ...

    async def replace_style_layer(self, group_id: str, layer: StyleLayer) -> None:
        """한 상대의 말투 층을 통째로 바꾼다 (`graph/style_layer.py`). 앞선 층은 남기지 않는다.

        같은 상대를 동시에 두 번 바꾸지 않는 것은 부르는 쪽(`style_projector`)의 잠금이 맡는다.
        """
        ...

    async def read_style_layer(self, group_id: str, contact_id: str) -> StyleLayer | None:
        """한 상대의 말투 층. 만든 적이 없으면 None."""
        ...

    async def remove_style_layer(self, group_id: str, contact_id: str) -> int:
        """한 상대의 말투 층을 지운다 (상대 삭제, 관찰도 목표도 없어진 경우). 지운 노드 수."""
        ...

    async def ping(self) -> None:
        """연결 확인. 실패하면 예외."""
        ...

    async def close(self) -> None: ...


class GraphitiStore:
    def __init__(self, graphiti: Graphiti) -> None:
        self._g = graphiti
        self._style_index_ready = False

    async def prepare(self) -> None:
        await self._g.build_indices_and_constraints()

    async def add_episode(
        self, *, name: str, body: str, reference_time: datetime, group_id: str, source_description: str
    ) -> None:
        await self._g.add_episode(
            name=name,
            episode_body=body,
            source_description=source_description,
            # graphiti 프롬프트는 REFERENCE_TIME을 UTC로 전제한다.
            # +09:00 그대로면 KST/UTC가 섞인다 (스파이크 11-08).
            reference_time=reference_time.astimezone(UTC),
            group_id=group_id,
            entity_types=ENTITY_TYPES,
            edge_types=EDGE_TYPES,
            edge_type_map=EDGE_TYPE_MAP,
            custom_extraction_instructions=EXTRACTION_INSTRUCTIONS,
        )

    async def search(
        self, query: str, group_id: str, center_node_uuid: str | None, limit: int
    ) -> list[GraphEdgeHit]:
        edges = await self._g.search(
            query, center_node_uuid=center_node_uuid, group_ids=[group_id], num_results=limit
        )
        return [
            GraphEdgeHit(
                uuid=e.uuid,
                name=e.name,
                fact=e.fact,
                valid_at=e.valid_at,
                invalid_at=e.invalid_at,
                episode_uuids=list(e.episodes or []),
                source_node_uuid=e.source_node_uuid,
                target_node_uuid=e.target_node_uuid,
            )
            for e in edges
        ]

    async def find_entity_uuid(self, group_id: str, name: str) -> str | None:
        result = await self._g.driver.execute_query(
            "MATCH (n:Entity {group_id: $group_id}) WHERE n.name = $name RETURN n.uuid AS uuid LIMIT 1",
            group_id=group_id,
            name=name,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        return records[0]["uuid"] if records else None

    async def event_neighbors(self, group_id: str, node_uuid: str) -> set[str]:
        result = await self._g.driver.execute_query(
            "MATCH (c:Entity {uuid: $uuid, group_id: $group_id})"
            "-[:RELATES_TO]-(e:Event {group_id: $group_id}) "
            "RETURN DISTINCT e.uuid AS uuid",
            uuid=node_uuid,
            group_id=group_id,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        return {r["uuid"] for r in records}

    async def event_info(self, group_id: str, uuids: set[str]) -> dict[str, EventInfo]:
        if not uuids:
            return {}
        result = await self._g.driver.execute_query(
            "MATCH (e:Event {group_id: $group_id}) WHERE e.uuid IN $uuids "
            "RETURN e.uuid AS uuid, e.event_type AS event_type, e.importance AS importance",
            group_id=group_id,
            uuids=sorted(uuids),
        )
        records = result[0] if isinstance(result, tuple) else result.records
        out: dict[str, EventInfo] = {}
        for r in records:
            imp = r["importance"]
            out[r["uuid"]] = EventInfo(
                uuid=r["uuid"], event_type=r["event_type"], importance=int(imp) if imp is not None else None
            )
        return out

    async def episode_refs(self, uuids: set[str]) -> dict[str, EpisodeRef]:
        if not uuids:
            return {}
        from graphiti_core.nodes import EpisodicNode

        nodes = await EpisodicNode.get_by_uuids(self._g.driver, sorted(uuids))
        return {n.uuid: EpisodeRef(uuid=n.uuid, name=n.name, valid_at=n.valid_at) for n in nodes}

    async def neighborhood(self, group_id: str, node_uuid: str) -> GraphNeighborhood:
        result = await self._g.driver.execute_query(
            "MATCH (c:Entity {uuid: $uuid, group_id: $group_id}) "
            "OPTIONAL MATCH (c)-[:RELATES_TO]-(e:Event {group_id: $group_id}) "
            "WITH c, collect(DISTINCT e) AS events "
            "UNWIND [c] + events AS s "
            "MATCH (s)-[r:RELATES_TO]-(:Entity {group_id: $group_id}) "
            "RETURN DISTINCT r.uuid AS uuid, r.name AS name, r.fact AS fact, r.valid_at AS valid_at, "
            "r.invalid_at AS invalid_at, r.episodes AS episodes, "
            "startNode(r).uuid AS source, endNode(r).uuid AS target",
            uuid=node_uuid,
            group_id=group_id,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        edges = [
            GraphEdgeHit(
                uuid=r["uuid"],
                name=r["name"] or "",
                fact=r["fact"] or "",
                valid_at=_as_datetime(r["valid_at"]),
                invalid_at=_as_datetime(r["invalid_at"]),
                episode_uuids=list(r["episodes"] or []),
                source_node_uuid=r["source"],
                target_node_uuid=r["target"],
            )
            for r in records
        ]
        uuids = sorted(
            {node_uuid} | {e.source_node_uuid for e in edges} | {e.target_node_uuid for e in edges}
        )
        result = await self._g.driver.execute_query(
            "MATCH (n:Entity {group_id: $group_id}) WHERE n.uuid IN $uuids "
            "RETURN n.uuid AS uuid, n.name AS name, labels(n) AS labels, n.summary AS summary, "
            "n.event_type AS event_type, n.importance AS importance",
            group_id=group_id,
            uuids=uuids,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        nodes = [
            GraphNodeInfo(
                uuid=r["uuid"],
                name=r["name"] or "",
                kind="person" if "Person" in r["labels"] else "event" if "Event" in r["labels"] else "other",
                summary=r["summary"] or "",
                event_type=r["event_type"],
                importance=int(r["importance"]) if r["importance"] is not None else None,
            )
            for r in records
        ]
        return GraphNeighborhood(nodes=nodes, edges=edges)

    async def relationship_facts(
        self, group_id: str, source_uuid: str, target_uuid: str
    ) -> list[RelationshipFact]:
        result = await self._g.driver.execute_query(
            "MATCH (a:Entity {uuid: $source, group_id: $group_id})"
            "-[r:RELATES_TO {name: 'Relationship'}]->(b:Entity {uuid: $target, group_id: $group_id}) "
            # 근거 에피소드의 발화 시각 중 가장 이른 것. 근거가 없는 사실도 빠지지 않게 OPTIONAL MATCH
            "OPTIONAL MATCH (e:Episodic {group_id: $group_id}) WHERE e.uuid IN r.episodes "
            "WITH r, min(e.valid_at) AS observed_at "
            "RETURN r.uuid AS uuid, r.fact AS fact, r.valid_at AS valid_at, r.speech_style AS speech_style, "
            "r.address_term AS address_term, r.hierarchy AS hierarchy, observed_at",
            source=source_uuid,
            target=target_uuid,
            group_id=group_id,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        return [
            RelationshipFact(
                uuid=r["uuid"],
                fact=r["fact"] or "",
                valid_at=_as_datetime(r["valid_at"]),
                speech_style=_text_or_none(r["speech_style"]),
                address_term=_text_or_none(r["address_term"]),
                hierarchy=_text_or_none(r["hierarchy"]),
                observed_at=_as_datetime(r["observed_at"]),
            )
            for r in records
        ]

    async def remove_episodes(self, group_id: str, names: list[str]) -> int:
        if not names:
            return 0
        result = await self._g.driver.execute_query(
            "MATCH (e:Episodic {group_id: $group_id}) WHERE e.name IN $names RETURN e.uuid AS uuid",
            group_id=group_id,
            names=names,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        uuids = sorted({r["uuid"] for r in records})
        if uuids:
            await self._remove_episode_nodes(group_id, uuids)
        return len(uuids)

    async def _remove_episode_nodes(self, group_id: str, gone: list[str]) -> None:
        """에피소드와, 그 에피소드만 근거인 사실(엣지)·개체(노드)를 지운다. 모델을 부르지 않는다.

        `graphiti.remove_episode`를 쓰지 않는다: 그 구현은 에피소드를 하나 지울 때마다 남는 개체의 요약을
        LLM으로 다시 만든다(2026-11-14 실측: 36건 삭제에 haiku 159회, 248초). 지우는 규칙은 그 구현과 같다 —
        다른 에피소드도 근거인 사실·개체는 남기고 근거 목록에서만 뺀다. 다른 점은 남는 개체의 요약을
        다시 만들지 않고 비운다는 것이다: 지운 대화의 내용이 요약에 남으면 안 되고, 이 앱은 개체 요약을
        읽지 않는다(검색은 사실 엣지를 쓴다). 요약은 다음 수집 때 graphiti가 다시 채운다.

        에피소드를 맨 나중에 지우므로 도중에 실패해도 같은 이름으로 다시 부르면 이어서 지운다.
        """
        run = self._g.driver.execute_query
        params = {"group_id": group_id, "gone": gone}
        # 1) 이 에피소드들이 언급한 개체: 다른 에피소드가 언급하지 않으면 지울 것, 언급하면 남길 것
        result = await run(
            "MATCH (e:Episodic {group_id: $group_id})-[:MENTIONS]->(n:Entity) WHERE e.uuid IN $gone "
            "WITH DISTINCT n "
            "OPTIONAL MATCH (o:Episodic)-[:MENTIONS]->(n) WHERE NOT o.uuid IN $gone "
            "WITH n, count(o) AS others "
            "RETURN n.uuid AS uuid, others",
            **params,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        orphans = sorted(r["uuid"] for r in records if int(r["others"]) == 0)
        survivors = sorted(r["uuid"] for r in records if int(r["others"]) > 0)
        # 2) 사실: 근거 목록에서 빼고, 근거가 남지 않으면 지운다
        await run(
            "MATCH (:Entity)-[r:RELATES_TO {group_id: $group_id}]->(:Entity) "
            "WHERE any(x IN r.episodes WHERE x IN $gone) "
            "SET r.episodes = [x IN r.episodes WHERE NOT x IN $gone] "
            "WITH r WHERE size(r.episodes) = 0 "
            "DELETE r",
            **params,
        )
        # 3) 개체: 이 에피소드만 언급한 것은 지우고, 남는 것은 요약을 비운다
        if orphans:
            await run(
                "MATCH (n:Entity {group_id: $group_id}) WHERE n.uuid IN $uuids DETACH DELETE n",
                group_id=group_id,
                uuids=orphans,
            )
        if survivors:
            await run(
                "MATCH (n:Entity {group_id: $group_id}) WHERE n.uuid IN $uuids SET n.summary = ''",
                group_id=group_id,
                uuids=survivors,
            )
        # 4) 에피소드 (MENTIONS 엣지와 함께)
        await run("MATCH (e:Episodic {group_id: $group_id}) WHERE e.uuid IN $gone DETACH DELETE e", **params)

    async def remove_group(self, group_id: str) -> int:
        result = await self._g.driver.execute_query(
            "MATCH (n {group_id: $group_id}) DETACH DELETE n RETURN count(*) AS removed",
            group_id=group_id,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        return int(records[0]["removed"]) if records else 0

    # ── 말투 층 (graph/style_layer.py) ──────────────────────────────────────────────────────────
    # 모든 노드에 `:Style` 라벨과 group_id·contact_id·build_id를 붙인다. Graphiti의 질의는 `Entity`·
    # `Episodic`·`Community` 라벨만 보므로 이 노드들은 수집·검색에 섞이지 않는다. `remove_group`은 라벨 없이
    # group_id로 지우므로 계정 삭제 때 함께 사라진다.

    async def replace_style_layer(self, group_id: str, layer: StyleLayer) -> None:
        """새 층을 `ready=false`로 다 쓴 뒤 켜고, 그다음에 옛 층을 지운다.

        질의 하나로 끝나지 않으므로(라벨마다 CREATE가 다르다) 읽는 쪽이 반쯤 쓴 층을 보지 않게 하려는
        순서다 — `read_style_layer`는 `ready=true`인 것만 본다. 도중에 실패하면 옛 층이 그대로 남고, 반쯤 쓴
        새 층은 다음 호출이 지운다(자기 build_id가 아닌 것을 모두 지운다).
        """
        run = self._g.driver.execute_query
        if not self._style_index_ready:
            await run("CREATE INDEX style_owner IF NOT EXISTS FOR (n:Style) ON (n.group_id, n.contact_id)")
            self._style_index_ready = True
        build = uuid4().hex
        owner: dict[str, Any] = {"group_id": group_id, "contact_id": layer.contact_id, "build_id": build}
        await run(
            "CREATE (c:Style:StyleContact) SET c = $props",
            props={**owner, "ready": False, **_contact_props(layer)},
        )
        children: list[tuple[str, str, list[dict[str, Any]]]] = [
            ("StyleTarget", "HAS_TARGET", [_target_props(layer.target)] if layer.target else []),
            ("StyleRegister", "HAS_REGISTER", [_register_props(r) for r in layer.registers]),
            ("StyleVoice", "HAS_VOICE", [_voice_props(layer.voice)] if layer.voice else []),
            ("StyleGap", "HAS_GAP", [_gap_props(g) for g in layer.gaps]),
        ]
        for label, rel, rows in children:
            if not rows:
                continue
            # label·rel은 위의 상수다 (입력에서 오지 않는다). seq는 그 종류 안에서의 순서
            await run(
                "MATCH (c:StyleContact {group_id: $group_id, contact_id: $contact_id, build_id: $build_id}) "
                "UNWIND $rows AS row "
                f"CREATE (c)-[:{rel}]->(x:Style:{label}) SET x = row",
                rows=[{**owner, "seq": seq, **row} for seq, row in enumerate(rows)],
                **owner,
            )
        links = [
            {"seq": seq, "event": r.trigger.event_uuid, "at": r.trigger.at}
            for seq, r in enumerate(layer.registers)
            if r.trigger is not None and r.trigger.event_uuid
        ]
        if links:
            # 사건 노드가 그 사이 지워졌으면 간선이 생기지 않는다 — 계기 없는 구간으로 남는다
            await run(
                "UNWIND $links AS l "
                "MATCH (x:StyleRegister {group_id: $group_id, contact_id: $contact_id, "
                "build_id: $build_id, seq: l.seq}) "
                "MATCH (ev:Entity {group_id: $group_id, uuid: l.event}) "
                "CREATE (x)-[:TRIGGERED_BY {at: l.at}]->(ev)",
                links=links,
                **owner,
            )
        if layer.entity_uuid:
            await run(
                "MATCH (c:StyleContact {group_id: $group_id, contact_id: $contact_id, build_id: $build_id}) "
                "MATCH (p:Entity {group_id: $group_id, uuid: $entity}) "
                "CREATE (c)-[:SAME_AS]->(p)",
                entity=layer.entity_uuid,
                **owner,
            )
        await run(
            "MATCH (c:StyleContact {group_id: $group_id, contact_id: $contact_id, build_id: $build_id}) "
            "SET c.ready = true",
            **owner,
        )
        await run(
            "MATCH (n:Style {group_id: $group_id, contact_id: $contact_id}) "
            "WHERE n.build_id <> $build_id DETACH DELETE n",
            **owner,
        )

    async def read_style_layer(self, group_id: str, contact_id: str) -> StyleLayer | None:
        result = await self._g.driver.execute_query(
            "MATCH (c:StyleContact {group_id: $group_id, contact_id: $contact_id, ready: true}) "
            "WITH c ORDER BY c.built_at DESC LIMIT 1 "
            "OPTIONAL MATCH (c)-[:SAME_AS]->(p:Entity) "
            "WITH c, head(collect(p.uuid)) AS entity "
            "OPTIONAL MATCH (c)-[r]->(x:Style) "
            "OPTIONAL MATCH (x)-[t:TRIGGERED_BY]->(ev:Entity) "
            "RETURN properties(c) AS contact, entity, type(r) AS rel, properties(x) AS props, "
            "ev.uuid AS event_uuid, ev.name AS event, t.at AS trigger_at",
            group_id=group_id,
            contact_id=contact_id,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        if not records:
            return None
        return _style_layer_from_rows(
            dict(records[0]["contact"]),
            records[0]["entity"],
            [
                (r["rel"], dict(r["props"]), r["event_uuid"], r["event"], r["trigger_at"])
                for r in records
                if r["rel"] is not None and r["props"] is not None
            ],
        )

    async def remove_style_layer(self, group_id: str, contact_id: str) -> int:
        result = await self._g.driver.execute_query(
            "MATCH (n:Style {group_id: $group_id, contact_id: $contact_id}) "
            "DETACH DELETE n RETURN count(*) AS removed",
            group_id=group_id,
            contact_id=contact_id,
        )
        records = result[0] if isinstance(result, tuple) else result.records
        return int(records[0]["removed"]) if records else 0

    async def ping(self) -> None:
        await self._g.driver.execute_query("RETURN 1 AS ok")

    async def close(self) -> None:
        await self._g.close()


def _contact_props(layer: StyleLayer) -> dict[str, Any]:
    """`StyleContact` 노드의 속성 (소유 표시 group_id·contact_id·build_id와 `ready`는 쓰는 쪽이 붙인다).

    `source_messages`가 None이면 Neo4j는 그 속성을 저장하지 않는다 — 되읽으면 None이다.
    """
    return {
        "name": layer.name,
        "built_at": layer.built_at,
        "based_on_messages": layer.based_on_messages,
        "unknown_messages": layer.unknown_messages,
        "source_messages": layer.source_messages,
        "senior_hint": layer.senior_hint,
        "two_valued_levels": [level for level, _ in layer.two_valued],
        "two_valued_counts": [count for _, count in layer.two_valued],
    }


def _target_props(target: StyleTarget) -> dict[str, Any]:
    return {
        "version": target.version,
        "formality": target.formality,
        "friendliness": target.friendliness,
        "directness": target.directness,
        "length": target.length,
        "emoji": target.emoji,
        "address_term": target.address_term,
    }


def _register_props(register: StyleRegister) -> dict[str, Any]:
    return {
        "kind": register.kind,
        "value": register.value,
        "start": register.start,
        "end": register.end,
        "count": register.count,
        "status": register.status,
        "message_ids": list(register.message_ids),
    }


def _voice_props(voice: StyleVoice) -> dict[str, Any]:
    return {"based_on": voice.based_on, "traits": list(voice.traits)}


def _gap_props(gap: Gap) -> dict[str, Any]:
    return {"kind": gap.kind, "observed": gap.observed, "target": gap.target, "count": gap.count}


def _style_layer_from_rows(
    contact: dict[str, Any],
    entity_uuid: str | None,
    rows: list[tuple[str, dict[str, Any], str | None, str | None, object]],
) -> StyleLayer:
    """`read_style_layer`의 질의 결과 → `StyleLayer`. 행은 (간선 타입, 노드 속성, 계기 uuid·이름·시각)."""
    seen: set[tuple[str, int]] = set()
    by_rel: dict[str, list[tuple[int, dict[str, Any], StyleTrigger | None]]] = {}
    for rel, props, event_uuid, event, trigger_at in rows:
        seq = int(props.get("seq", 0))
        if (rel, seq) in seen:  # 계기 간선이 둘이면 같은 구간이 두 줄로 온다 — 첫 줄만 쓴다
            continue
        seen.add((rel, seq))
        trigger = (
            StyleTrigger(event_uuid=event_uuid, event=event or "", at=_as_datetime(trigger_at))
            if event_uuid
            else None
        )
        by_rel.setdefault(rel, []).append((seq, props, trigger))
    for items in by_rel.values():
        items.sort(key=lambda item: item[0])

    def first(rel: str) -> dict[str, Any] | None:
        return by_rel[rel][0][1] if by_rel.get(rel) else None

    target, voice = first("HAS_TARGET"), first("HAS_VOICE")
    built_at = _as_datetime(contact.get("built_at"))
    return StyleLayer(
        contact_id=str(contact["contact_id"]),
        name=contact.get("name") or "",
        built_at=built_at or datetime.fromtimestamp(0, UTC),
        based_on_messages=int(contact.get("based_on_messages") or 0),
        unknown_messages=int(contact.get("unknown_messages") or 0),
        # 이 속성을 싣기 전에 쓴 층에는 없다 — None(모름)으로 읽고, 읽는 쪽이 그 층을 믿지 않는다
        source_messages=int(source) if (source := contact.get("source_messages")) is not None else None,
        senior_hint=bool(contact.get("senior_hint")),
        two_valued=tuple(
            (str(level), int(count))
            for level, count in zip(
                contact.get("two_valued_levels") or [], contact.get("two_valued_counts") or [], strict=False
            )
        ),
        target=StyleTarget(
            version=int(target["version"]),
            formality=int(target["formality"]),
            friendliness=int(target["friendliness"]),
            directness=int(target["directness"]),
            length=str(target["length"]),
            emoji=str(target["emoji"]),
            address_term=_text_or_none(target.get("address_term")),
        )
        if target is not None
        else None,
        registers=tuple(
            StyleRegister(
                kind=props["kind"],
                value=str(props["value"]),
                start=_as_datetime(props["start"]) or datetime.fromtimestamp(0, UTC),
                end=_as_datetime(props.get("end")),
                count=int(props["count"]),
                status=str(props["status"]),
                message_ids=tuple(props.get("message_ids") or ()),
                trigger=trigger,
            )
            for _, props, trigger in by_rel.get("HAS_REGISTER", [])
        ),
        voice=StyleVoice(based_on=int(voice["based_on"]), traits=tuple(voice.get("traits") or ()))
        if voice is not None
        else None,
        gaps=tuple(
            Gap(
                kind=props["kind"],
                observed=str(props.get("observed") or ""),
                target=str(props.get("target") or ""),
                count=int(props["count"]),
            )
            for _, props, _ in by_rel.get("HAS_GAP", [])
        ),
        entity_uuid=entity_uuid,
    )


def _text_or_none(value: object) -> str | None:
    """추출 속성은 모델이 채운다 — 빈 글자·글자가 아닌 값은 없는 것으로 본다."""
    return value.strip() or None if isinstance(value, str) else None


def _as_datetime(value: object) -> datetime | None:
    """Neo4j 시간 값(neo4j.time.DateTime)·ISO 문자열·datetime을 시간대 있는 datetime으로."""
    if value is None:
        return None
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace("Z", "+00:00"))
    elif not isinstance(value, datetime):
        to_native = getattr(value, "to_native", None)
        if to_native is None:
            return None
        value = to_native()
    assert isinstance(value, datetime)
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)
