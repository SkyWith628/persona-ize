"""D 경로 사실 맥락 검색기 (design.md §3-2 `purpose=context`).

- 질의 = 상황 + 초안. Graphiti 하이브리드 검색(BM25 + 임베딩, RRF)으로 엣지(사실 문장)를 받는다.
- 범위: 사용자 그래프(group_id=user_id) 안에서 상대 노드를 중심으로 거리 재정렬하고, **양 끝 중 하나가 상대
  노드이거나 상대와 연결된 Event 노드인 엣지만** 남긴다. 거리 재정렬만으로는 다른 방의 사실이 섞였다(11-08
  첫 실측: 팀장 질의에 친구 방 홈커밍, 동기 질의에 동생 방 케이크). Person 이웃(사용자 자신, 다른 상대)은
  기준으로 삼지 않는다 — 사용자 노드는 모든 방에 걸쳐 있어서 걸러지는 게 없기 때문이다.
  상대 노드는 그래프에 넣을 때 쓴 이름(`Contact.name_in_graph` — 별칭을 바꿔도 처음 수집한 이름)으로
  찾는다. 그 이름과 정확히 일치하는 노드가 없으면(아직 수집 전, 호칭으로만 병합된 경우) **사실 맥락을
  비운다** — 예전에는 필터 없이 돌려줘 다른 상대의 사실이 섞일 수 있었다.
- 요청 이전 데이터만: 출처 에피소드 중 하나라도 `as_of` 이후면 그 사실을 버린다 (평가에서 미래 유출 방지).
  이미 무효화된(invalid_at ≤ as_of) 사실도 버린다 — 지금 어조를 정하는 데는 현재 관계가 맞다.
- 재정렬(11-09, 백로그 A2): Graphiti의 순위는 BM25 비중이 커서 "주간보고 초안 공유"처럼 질의와 무관한 사실이
  상위에 왔다. 남은 후보를 **질의-사실 임베딩 유사도(로컬 e5) + 최근성**으로 다시 매기고, 1위보다 많이
  떨어지는 사실은 버린다. LLM 호출은 없다.
- 결과 `text`는 사실 문장 그대로. 프롬프트의 [사실 맥락] 블록에 들어가며 "어조 조정에만 사용"한다.
- 관계 상태 슬롯(v3, 11-16): 위 검색은 **초안과 비슷한 사실**을 고른다. 그런데 어조를 정하는 것은 초안과
  비슷한 사실이 아니라 지금의 관계다 — "어제 예민했어요, 미안합니다"(E004)에 점심 제안이 뽑히고, 정작 필요한
  "'파트장님'이라 부르며 존댓말을 쓴다"는 빠졌다. 그래서 질의와 무관하게 **상대 노드에 닿은 Relationship
  사실 가운데 가장 최근 `STATE_RECENT`건**을 먼저 넣고, 그 뒤에 질의 검색 결과를 둔다. LLM 호출은 없다.
  - **무효화 여부는 보지 않는다.** 로컬 그래프 둘(demo·eval, 합성 36건)에서 무효화된 사실 26건 중 11건이
    유효 시각 1시간 안에 무효화됐다 — 같은 대화 안에서 다음 메시지가 앞 사실을 덮어쓴 추출 부산물이다.
    "'파트장님'으로 존댓말로 대한다", "공식 자리에서는 존댓말을 쓰기로 했다"처럼 지금도 참인 사실이 무효로
    찍혀 있어, 무효화를 '관계가 바뀌었다'는 신호로 쓰면 틀린 안내가 된다(처음엔 그렇게 만들었다가 실측 뒤
    뺐다). 최근 순으로 넣으면 실제로 바뀐 경우에도 새 사실이 함께 들어가고, 프롬프트에 날짜가 찍힌다.
  - 질의 검색 쪽의 무효화 필터(위)는 그대로다 — 바꾸려면 평가로 따로 확인한다.
  - `as_of` 이후 출처는 여기서도 버린다. `state_slots=False`면 v2와 같다.
  - **시각은 근거 메시지의 발화 시각이다(v4, 11-18).** v3는 모델이 적은 `valid_at`을 먼저 썼는데, 로컬
    그래프 105건 중 13건이 근거 메시지보다 정확히 9시간 늦었다(한국 시간을 UTC로 적음,
    docs/knowledge-graph.md 10절). 그래서 방금(9시간 안) 말한 관계 사실이 '요청 이후'로 보여 빠졌고,
    최근 3건의 순서와 프롬프트에 찍히는 날짜가 틀어졌다. 근거 에피소드의 시각(수집 코드가 넣은 값) 중
    가장 이른 것을 쓰고, 근거를 못 찾은 사실만 `valid_at`으로 물러난다 — `persona_signals.py`의
    `observed_at`과 같은 기준이다. 질의 검색 쪽 재정렬의 시각(`valid_at` 먼저)은 그대로다: 거기서는
    걸러내기가 이미 출처 시각으로 돌고, 바꾸면 모든 D 사례의 점수가 움직여 따로 평가해야 한다.
- 질의 검색의 무효화 처리 방식(`invalidation_mode`, 11-16 재설계 4.4): 위 필터를 통째로 없애면 바뀐 회의
  날짜처럼 실제로 대체된 사실이 돌아와 거짓 경고를 낼 수 있고, 그대로 두면 추출 부산물 때문에 지금도 참인
  사실이 빠진다. 어느 쪽이 나은지는 평가로 정해야 해서 세 방식을 고를 수 있게만 했다. **기본은 `trust`로
  지금까지와 똑같다.** 관계 상태 슬롯은 이 값과 무관하다(원래 무효화를 보지 않는다).
  - `trust`: 무효화된(invalid_at ≤ as_of) 사실을 버린다.
  - `ignore`: invalid_at을 보지 않는다.
  - `artifacts`: 추출 부산물로 보이는 무효화만 무시한다(그 사실을 남긴다). 부산물로 보는 경우는 둘이다.
    (1) invalid_at이 유효 시각에서 `ARTIFACT_WINDOW`(1시간) 안이다. (2) 무효화한 메시지가 이 사실의 출처와
    같은 대화이고 같은 날(KST)이다. 엣지에는 '누가 무효화했는지'가 없어서, (2)는 상대 주변 사실들의 출처
    에피소드 가운데 **발화 시각이 invalid_at과 정확히 같은 것**을 무효화한 메시지로 본다(Graphiti는 새
    사실의 유효 시각을 옛 사실의 invalid_at으로 쓴다). 그런 에피소드를 못 찾으면 부산물인지 알 수 없으므로
    무효화를 믿는다 — 며칠 뒤에 대체된 사실은 어느 경우에도 계속 걸러진다.
  - `trust`가 아니면 버전 문자열에 `+inv-artifacts`/`+inv-ignore`가 붙어 실행 기록에서 구분된다.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone
from typing import Literal, get_args
from uuid import UUID

from app.ai.embeddings import Embedder, cosine
from app.domain.conversation import exception_kind
from app.domain.rewrite import RetrievedExample
from app.graph.store import EpisodeRef, EventInfo, GraphEdgeHit, GraphStore
from app.repositories.base import ContactRepo

SIMILARITY_WEIGHT = 0.75
RECENCY_WEIGHT = 0.15
RANK_WEIGHT = 0.10
RECENCY_HALF_LIFE_DAYS = 30.0
RELATIVE_CUTOFF = 0.12  # 1위(가중 전) 점수보다 이만큼 낮으면 버린다 (무관한 사실 억제)
MIN_KEEP = 2  # 임계와 무관하게 남기는 최소 사실 수
# 사건 유형 가중 (schema.Event.event_type). 일상 상태 공유(주간보고·회의록)는 어조 판단에 덜 중요하다.
EVENT_TYPE_WEIGHT = {
    "conflict": 1.0,
    "apology": 1.0,
    "refusal": 1.0,
    "promise": 1.0,
    "request": 0.95,
    "schedule": 0.95,
    "other": 0.85,
    "status": 0.75,
}
DEFAULT_IMPORTANCE = 5  # 모델이 importance를 안 채운 사건
STATE_EDGE_NAME = "Relationship"  # schema.EDGE_TYPES — 사람↔사람 관계·말투·호칭 사실
STATE_RECENT = 3  # 가장 최근 관계 사실 몇 건을 질의와 무관하게 넣는가
# 질의 검색에서 invalid_at을 어떻게 다룰지 (모듈 설명 참고). 기본 trust = 지금까지의 동작
InvalidationMode = Literal["trust", "artifacts", "ignore"]
ARTIFACT_WINDOW = timedelta(hours=1)  # 유효해진 뒤 이 시간 안의 무효화는 추출 부산물로 본다
KST = timezone(timedelta(hours=9))  # '같은 날'은 사용자의 달력(한국 시간) 기준이다
BASE_VERSION = "graph-context-v4"

log = logging.getLogger(__name__)


@dataclass
class _Candidate:
    hit: GraphEdgeHit
    when: datetime | None
    source_ids: list[str]
    rank: int  # Graphiti 순위 (0부터)
    score: float = 0.0  # 가중 점수 (정렬용)
    base: float = 0.0  # 가중 전 점수 (임계용)


class GraphContextRetriever:
    # v1: Graphiti 순위 그대로 / v2: 유사도+최근성 재정렬 / v3: 관계 상태 슬롯을 앞에 둔다
    # v4: 관계 상태 슬롯의 시각을 근거 메시지 발화 시각으로 (모델이 적은 valid_at은 9시간 어긋날 수 있다)
    # 무효화 처리 방식이 trust가 아니면 인스턴스에서 `+inv-<방식>`을 붙인다 (실행 기록에서 구분하려고).
    # 합성 검색기 버전(문체 버전 + 이 문자열)이 DB 열 200자를 넘지 않는지 확인했다(가장 긴 경우 30자).
    version = BASE_VERSION

    def __init__(
        self,
        store: GraphStore,
        contacts: ContactRepo,
        top_k: int = 4,
        oversample: int = 4,
        embedder: Embedder | None = None,
        state_slots: bool = True,
        invalidation_mode: InvalidationMode = "trust",
    ) -> None:
        if invalidation_mode not in get_args(InvalidationMode):
            # 오타가 조용히 trust나 ignore로 동작하면 평가 비교가 틀어진다
            raise ValueError(f"unknown invalidation_mode: {invalidation_mode!r}")
        self._store = store
        self._contacts = contacts
        self._top_k = top_k
        self._oversample = oversample
        self._embedder = embedder  # None이면 재정렬 없이 Graphiti 순위를 쓴다 (v1 동작)
        self._state_slots = state_slots  # False면 질의 검색만 (v2 동작)
        self._invalidation_mode: InvalidationMode = invalidation_mode
        if invalidation_mode != "trust":
            self.version = f"{BASE_VERSION}+inv-{invalidation_mode}"

    async def retrieve(
        self,
        *,
        user_id: str,
        contact_id: UUID,
        draft_text: str,
        situation: str,
        top_k: int = 4,
        as_of: datetime | None = None,
    ) -> list[RetrievedExample]:
        query = "\n".join(part for part in (situation.strip(), draft_text.strip()) if part)
        if not query:
            return []
        k = self._top_k or top_k
        contact = await self._contacts.get(user_id, contact_id)
        # 그래프에 넣을 때 쓴 이름으로 찾는다 (별칭을 바꿔도 노드 이름은 처음 수집한 이름이다).
        center = await self._store.find_entity_uuid(user_id, contact.name_in_graph)
        if center is None:
            # 상대 노드가 없으면 '이 상대와 관련된 사실'을 가려낼 기준이 없다. 필터 없이 돌려주면
            # 다른 상대의 사실이 섞인다 — 사실 맥락 없이 간다 (2026-11-11 검토).
            return []
        cutoff = as_of or datetime.now(UTC)
        state = await self._relationship_state(user_id, center, cutoff) if self._state_slots else []
        hits = await self._store.search(query, user_id, center, k * self._oversample)
        allowed: set[str] | None = {center} | await self._store.event_neighbors(user_id, center)
        refs = await self._store.episode_refs({u for h in hits for u in h.episode_uuids})

        candidates: list[_Candidate] = []
        # artifacts 방식에서만, 처음 필요해질 때 한 번 읽는다 (발화 시각 → 그 시각의 에피소드 이름들)
        spoken_at: dict[datetime, set[str]] | None = None
        state_ids = {s.id for s in state}
        # 관계 상태로 이미 넣은 메시지에서 나온 사실은 질의 검색에서 다시 넣지 않는다
        seen_sources: set[frozenset[str]] = {frozenset(s.source_message_ids) for s in state} - {frozenset()}
        for rank, h in enumerate(hits):
            if h.uuid in state_ids:
                continue
            if allowed is not None and not ({h.source_node_uuid, h.target_node_uuid} & allowed):
                continue
            eps = [refs[u] for u in h.episode_uuids if u in refs]
            # 같은 메시지에서 나온 사실이 둘이면 하나만 (2차 실측: c1:m01 "주간보고" 사실이 두 번 들어감)
            source_key = frozenset(e.name for e in eps)
            if source_key and source_key in seen_sources:
                continue
            seen_sources.add(source_key)
            times = [e.valid_at for e in eps if e.valid_at is not None]
            if any(t >= cutoff for t in times):
                continue
            if h.invalid_at is not None and h.invalid_at <= cutoff:
                if self._invalidation_mode == "trust":
                    continue
                if self._invalidation_mode == "artifacts" and not _within_artifact_window(h, eps):
                    if spoken_at is None:
                        spoken_at = await self._episode_names_by_time(user_id, center, refs)
                    if not _same_day_same_conversation(h, eps, spoken_at.get(h.invalid_at, set())):
                        continue  # 부산물로 볼 근거가 없다 — 실제로 대체된 사실로 보고 버린다
            when = h.valid_at or (max(times) if times else None)
            candidates.append(_Candidate(hit=h, when=when, source_ids=sorted(e.name for e in eps), rank=rank))

        if self._embedder is not None and candidates:
            endpoints = {c.hit.source_node_uuid for c in candidates} | {
                c.hit.target_node_uuid for c in candidates
            }
            events = await self._store.event_info(user_id, endpoints)
            candidates = await self._rerank(query, candidates, cutoff, events)
        chosen = candidates[:k]

        return state + [
            RetrievedExample(
                id=c.hit.uuid,
                purpose="context",
                text=c.hit.fact,
                speaker_role="graph",
                sent_at=c.when,
                source_message_ids=c.source_ids,
                score=round(c.score, 4) if self._embedder is not None else None,
            )
            for c in chosen
        ]

    async def _episode_names_by_time(
        self, user_id: str, center: str, known: dict[str, EpisodeRef]
    ) -> dict[datetime, set[str]]:
        """발화 시각 → 그 시각에 말한 에피소드 이름(`c3:m08`)들. 무효화한 메시지를 찾는 데 쓴다.

        엣지에는 무효화한 에피소드가 적혀 있지 않다. 대신 invalid_at이 무효화한 메시지의 발화 시각과 같으므로
        시각으로 거꾸로 찾는다. 범위는 상대 주변 사실들의 출처 에피소드다(검색 결과의 출처 + 이웃 조회) —
        어떤 사실의 출처로도 남지 않은 메시지는 찾지 못한다. 이웃 조회가 실패하면 검색 결과의 출처만 쓴다
        (찾지 못한 무효화는 믿으므로, 실패해도 더 많이 걸러질 뿐 틀린 사실이 돌아오지는 않는다).
        """
        refs = dict(known)
        try:
            hood = await self._store.neighborhood(user_id, center)
            missing = {u for e in hood.edges for u in e.episode_uuids} - refs.keys()
            refs.update(await self._store.episode_refs(missing))
        except Exception as exc:  # noqa: BLE001 - 부분 장애는 축소 동작
            log.warning("episode lookup for invalidation check failed: %s", exception_kind(exc))
        out: dict[datetime, set[str]] = {}
        for ref in refs.values():
            if ref.valid_at is not None:
                out.setdefault(ref.valid_at, set()).add(ref.name)
        return out

    async def _relationship_state(
        self, user_id: str, center: str, cutoff: datetime
    ) -> list[RetrievedExample]:
        """상대 노드에 닿은 Relationship 사실 가운데 가장 최근 `STATE_RECENT`건 (최근 순).

        '최근'과 결과의 `sent_at`은 근거 메시지의 발화 시각이다 (모듈 설명의 v4).

        질의와 무관하다 — 어조는 초안의 주제가 아니라 지금의 관계가 정한다. 무효화 표시는 보지 않는다
        (모듈 설명 참고). 이 조회가 실패해도 질의 검색은 계속한다 (사실 맥락 전체를 잃지 않게).
        """
        try:
            hood = await self._store.neighborhood(user_id, center)
            edges = [
                e
                for e in hood.edges
                if e.name == STATE_EDGE_NAME and center in (e.source_node_uuid, e.target_node_uuid)
            ]
            refs = await self._store.episode_refs({u for e in edges for u in e.episode_uuids})
        except Exception as exc:  # noqa: BLE001 - 부분 장애는 축소 동작
            log.warning("relationship state lookup failed, continuing without it: %s", exception_kind(exc))
            return []

        recent: list[_Candidate] = []
        for e in edges:
            eps = [refs[u] for u in e.episode_uuids if u in refs]
            times = [ep.valid_at for ep in eps if ep.valid_at is not None]
            # 근거 메시지의 발화 시각(가장 이른 것)이 먼저다. 모델이 적은 valid_at은 근거를 못 찾았을 때만
            when = min(times) if times else e.valid_at
            # 요청 시점 이후에 알게 된 사실은 쓰지 않는다 (평가의 미래 유출 방지)
            if any(t >= cutoff for t in times) or (when is not None and when >= cutoff):
                continue
            recent.append(_Candidate(hit=e, when=when, source_ids=sorted(ep.name for ep in eps), rank=0))
        oldest = datetime.min.replace(tzinfo=UTC)
        recent.sort(key=lambda c: (c.when or oldest, c.hit.uuid), reverse=True)

        out: list[RetrievedExample] = []
        seen: set[frozenset[str]] = set()
        for cand in recent:
            if len(out) >= STATE_RECENT:
                break
            key = frozenset(cand.source_ids)
            if key and key in seen:  # 같은 메시지에서 나온 관계 사실은 하나만
                continue
            seen.add(key)
            out.append(
                RetrievedExample(
                    id=cand.hit.uuid,
                    purpose="context",
                    text=cand.hit.fact,
                    speaker_role="graph",
                    sent_at=cand.when,
                    source_message_ids=cand.source_ids,
                    score=None,
                )
            )
        return out

    async def _rerank(
        self, query: str, candidates: list[_Candidate], cutoff: datetime, events: dict[str, EventInfo]
    ) -> list[_Candidate]:
        """유사도·최근성·원래 순위를 합치고 사건 유형·중요도로 가중한 뒤, 1위에서 떨어지는 사실을 버린다."""
        assert self._embedder is not None
        q = await self._embedder.embed_query(query)
        vecs = await self._embedder.embed_passages([c.hit.fact for c in candidates])
        n = len(candidates)
        for c, v in zip(candidates, vecs, strict=True):
            sim = cosine(q, v)
            if c.when is not None:
                days = max((cutoff - c.when).total_seconds() / 86400.0, 0.0)
                recency = math.exp(-days / RECENCY_HALF_LIFE_DAYS * math.log(2))
            else:
                recency = 0.5
            rank_prior = 1.0 - (c.rank / n if n > 1 else 0.0)
            base = SIMILARITY_WEIGHT * sim + RECENCY_WEIGHT * recency + RANK_WEIGHT * rank_prior
            event = events.get(c.hit.source_node_uuid) or events.get(c.hit.target_node_uuid)
            c.base = base
            c.score = base * _event_weight(event)
        # 임계는 가중 전 점수(질의 관련성)로 자른다. 가중 점수로 자르면 중요도 낮은 사건이 관련성과 무관하게
        # 잘려 나간다 (11-09 repeat3: 최유진 '밥 약속' 사실이 빠져 recall 1.0→0.5). 최소 2건은 남긴다.
        candidates.sort(key=lambda c: -c.base)
        best_base = candidates[0].base
        kept = [c for i, c in enumerate(candidates) if i < MIN_KEEP or best_base - c.base <= RELATIVE_CUTOFF]
        kept.sort(key=lambda c: -c.score)
        return kept


def _event_weight(event: EventInfo | None) -> float:
    """사람↔사람(Relationship) 사실은 1.0. 사건 사실은 유형 × 중요도(1~10 → 0.735~1.05)."""
    if event is None:
        return 1.0
    type_w = EVENT_TYPE_WEIGHT.get(event.event_type or "other", 0.85)
    importance = event.importance if event.importance is not None else DEFAULT_IMPORTANCE
    importance_w = 0.7 + 0.35 * (max(1, min(importance, 10)) / 10)
    return type_w * importance_w


def _fact_start(hit: GraphEdgeHit, eps: list[EpisodeRef]) -> datetime | None:
    """사실이 유효해진 시각. 엣지에 없으면 가장 이른 출처 메시지의 발화 시각으로 대신한다."""
    if hit.valid_at is not None:
        return hit.valid_at
    times = [e.valid_at for e in eps if e.valid_at is not None]
    return min(times) if times else None


def _conversation_of(episode_name: str) -> str:
    """에피소드 이름 `c3:m08`에서 대화 부분 `c3`. 대화 키에 `:`가 있어도 마지막 것이 메시지 구분이다."""
    return episode_name.rsplit(":", 1)[0]


def _within_artifact_window(hit: GraphEdgeHit, eps: list[EpisodeRef]) -> bool:
    """유효해진 지 `ARTIFACT_WINDOW` 안에 무효화됐는가 — 같은 대화의 다음 메시지가 덮어쓴 추출 부산물.

    시작 시각을 모르거나 invalid_at이 그보다 이르면(시간이 거꾸로) 판단하지 않는다.
    """
    start = _fact_start(hit, eps)
    if start is None or hit.invalid_at is None:
        return False
    return timedelta(0) <= hit.invalid_at - start <= ARTIFACT_WINDOW


def _same_day_same_conversation(hit: GraphEdgeHit, eps: list[EpisodeRef], invalidators: set[str]) -> bool:
    """무효화한 메시지(`invalidators`, 에피소드 이름)가 이 사실의 출처와 같은 대화·같은 날(KST)인가.

    무효화한 메시지를 못 찾았으면(빈 집합) 알 수 없으므로 False — 무효화를 믿는다.
    """
    start = _fact_start(hit, eps)
    if start is None or hit.invalid_at is None or not invalidators:
        return False
    if hit.invalid_at < start or start.astimezone(KST).date() != hit.invalid_at.astimezone(KST).date():
        return False
    own = {_conversation_of(e.name) for e in eps}
    return bool(own & {_conversation_of(name) for name in invalidators})
