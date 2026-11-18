# 지식그래프 구조 (2026-11-18 기준)

코드에서 읽어 정리한 현재 구조다. 정본은 `backend/app/graph/`이고, 이 문서와 코드가 다르면 코드가 맞다.
스키마의 배경과 스파이크 기록은 `graph/graph_schema.md`·`graph/graph-spike-report.md`, 재설계 논의는 `docs/graph-redesign-2026-11-16.md`.

## 1. 한눈에

- **무엇인가**: 대화 메시지에서 뽑은 사람·사건·관계의 시간 그래프 (D 경로). Graphiti 0.31.2가 Neo4j에 만든다.
- **단위**: 메시지 1건 = 에피소드 1건. 추출은 Claude `GRAPH_LLM_MODEL`(기본 haiku-4-5), 임베딩은 백엔드의 로컬 e5, 리랭커는 패스스루.
- **격리**: 모든 노드·엣지에 `group_id = user_id`. 사용자 그래프끼리는 섞이지 않는다.
- **두 저장소**: 사건·관계는 Neo4j에 저장한다. 말투 프로필(구간·바뀐 시점)은 저장하지 않고 PostgreSQL 메시지에서 읽을 때 규칙으로 계산한다(`app/ai/register*.py`).

```mermaid
flowchart LR
  M[PostgreSQL messages] -->|episodes.py: 본문 만들기| E[에피소드 본문]
  E -->|ingest.py: 사용자별 시각 순 add_episode| G[(Neo4j / Graphiti)]
  G --> R[retriever.py: 첨삭 프롬프트의 사실 맥락]
  G --> P[persona_signals.py: 설정 갱신 제안]
  G --> T[trigger.py: 말투가 바뀐 계기·범위 단서]
  G --> V["GET /v1/contacts/{id}/graph: 화면"]
  M -->|규칙 계산, 저장 안 함| S[말투 프로필 app/ai/register]
  S --> T
```

## 2. 논리 스키마 (`schema.py`)

클래스 docstring과 Field 설명이 그대로 추출 프롬프트에 들어간다.

### 엔티티

| 타입 | 뜻 | 속성 |
|---|---|---|
| `Person` | 대화에 나오는 사람 (본인·상대·제3자) | `role` 직업·직책·가족 관계 |
| `Event` | 시점이 있는 사건·약속·상태 변화 | `event_type` request / refusal / apology / schedule / promise / conflict / status / other · `status` open / resolved · `importance` 1~10 |

사람과 사건만 엔티티다. 음식·문서·물건은 엔티티로 만들지 않고 그것이 등장한 사건을 `Event`로 만든다.

### 엣지

| 타입 | 방향 | 속성 |
|---|---|---|
| `Relationship` | Person → Person (source가 target을 어떻게 대하나) | `relation_type` family / friend / colleague / partner / acquaintance · `hierarchy` target_higher / target_lower / equal · `speech_style` 반말 / 존댓말 / 혼용 · `address_term` source가 target을 직접 부른 말 · `closeness` 1~5 |
| `Involved` | Person → Event | `participant_role` 당사자 / 상대 / 요청자 / 수행자 / 목격자 / 관련자 · `feeling` |

- 허용 조합은 `EDGE_TYPE_MAP`의 둘뿐이다: (Person, Person) → Relationship, (Person, Event) → Involved.
- 상하 관계는 `relation_type`이 아니라 `hierarchy`에 적는다. 앱의 `relationship_type`으로 옮길 때 `colleague + target_higher → superior`, `colleague + target_lower → subordinate`.
- 한 쌍에 유효한 Relationship 사실은 하나라는 것이 추출 규칙이다. 바뀌면 새 사실을 만들고 옛 사실은 끝난 것으로 본다.
- 취소·거절·불참·연기도 `Involved` 사실로 남긴다.

### 추출 지시문 (`EXTRACTION_INSTRUCTIONS`)

메시지 형식 읽는 법, 호칭 병합(가장 완전한 실명을 엔티티 이름으로), 엣지 이름 제한, 말투는 발화자의 어미로만 판단, `(=YYYY-MM-DD)` 날짜를 그대로 옮겨 적기, 민감한 특성 추정 금지를 담는다.

## 3. Neo4j에 실제로 들어가는 모양

`store.py`의 Cypher 기준이다.

| 종류 | 라벨 / 타입 | 주요 속성 |
|---|---|---|
| 개체 노드 | `:Entity` + `:Person` 또는 `:Event` | `uuid`, `name`, `summary`, `group_id`, 추출 속성(`event_type`, `importance` 등) |
| 에피소드 노드 | `:Episodic` | `uuid`, `name`(`c1:m03`), `content`, `valid_at`(메시지 발화 시각), `group_id` |
| 사실 엣지 | `(:Entity)-[:RELATES_TO]->(:Entity)` | `uuid`, `name`(`Relationship` 또는 `Involved`), `fact`(사실 문장), `valid_at`, `invalid_at`, `episodes`(근거 에피소드 uuid 목록), `group_id`, 추출 속성(`speech_style`, `address_term`, `hierarchy` 등) |
| 언급 엣지 | `(:Episodic)-[:MENTIONS]->(:Entity)` | — |

- Neo4j의 관계 타입은 항상 `RELATES_TO`다. `Relationship`/`Involved`는 엣지의 `name` 속성이다. 실제 데이터에는 `name`이 `RELATES_TO`인 엣지도 섞여 있다(10절).
- 그 밖에 Graphiti가 붙이는 속성: 개체 `labels`·`name_embedding`·`created_at`, 사실 엣지 `fact_embedding`·`reference_time`·`expired_at`·`source_node_uuid`·`target_node_uuid`·`created_at`, 에피소드 `source`(`message`)·`source_description`·`entity_edges`·`created_at`.
- 모든 사실은 `episodes`로 출처 메시지를 가진다. 삭제와 `as_of` 필터가 이것에 기댄다.
- 개체 요약(`summary`)은 앱이 읽지 않는다. 검색은 사실 엣지를 쓴다.

확인용 Cypher(읽기 전용)는 `docs/api.md` 맨 아래.

## 4. 만드는 과정

### 에피소드 본문 (`episodes.py`, `dates.py`)

```
[2026-10-05 월 09:31] 김민수 → 박지현: 다음 주 수요일(=2026-10-14)까지 가능합니다
```

- 날짜·요일·시각은 한국 시간이다. 수신자를 적어 짧은 답에서 자기참조 엣지가 생기는 것을 막는다.
- 상대 날짜는 코드가 먼저 계산해 `(=…)`로 붙이고 모델은 옮겨 적기만 한다. 담화 문맥(앞 메시지가 특정한 요일)은 대화방 안에서만 이어지므로 **대화방 메시지 전체**를 넘겨야 한다.
- 에피소드 이름은 `{대화방 source_key}:{메시지 source_key}`. `reference_time`은 UTC로 바꿔 넣는다(Graphiti 프롬프트가 UTC를 전제).
- 상대 노드 이름은 `Contact.name_in_graph`(처음 수집할 때의 이름). 별칭을 바꿔도 노드 이름은 그대로다.

### 수집 (`ingest.py`)

- 미수집 메시지를 **사용자별 잠금 아래, 대화방을 가리지 않고 전체 시각 순**으로 `add_episode` 한다. Graphiti가 넣는 순서대로 앞 사실을 무효화하기 때문이다. 잠금은 서버 프로세스 하나 안에서만 유효하다.
- 가져오기 API 뒤에는 백그라운드로 돈다. 작업의 `graph_status`: skipped → pending → running → completed / failed / limited.
- 에피소드 하나에 haiku 약 8~9회, 10~15초.

PostgreSQL 쪽 상태:

| 위치 | 뜻 |
|---|---|
| `messages.graph_ingested_at` | 수집 완료 표시 (재실행이 멱등) |
| `messages.graph_attempts`, `graph_held_at` | 실패 횟수와 보류. `GRAPH_EPISODE_MAX_ATTEMPTS`(기본 3)를 넘으면 보류하고 다음 메시지로 간다. 일시 장애는 세지 않는다 |
| `usage_counters.graph_episodes` | 사용자·일 단위의 지워지지 않는 카운터 (수집 상한용) |

- 상한(`GRAPH_INGEST_USER_MESSAGE_CAP`, `GRAPH_INGEST_DAILY_GLOBAL_CAP`)은 API 경로에만 건다. 메시지 1건이 1, 본문 1,000자마다 1을 더 센다. 예산이 모자라면 가장 최근 메시지부터 넣는다. 운영자 스크립트 경로는 상한을 타지 않는다.
- 서버가 죽으면 미수집분은 다음 시작 때 `resume_all`이 잇는다(`GRAPH_RESUME_ON_START`).

### 삭제 (`store.py`)

- 대화·메시지 삭제: `remove_episodes`가 에피소드를 이름으로 찾아 Cypher로 직접 지운다. 그 에피소드만 근거인 사실·개체는 함께 지우고, 다른 근거가 남은 사실은 `episodes` 목록에서만 뺀다. 남는 개체의 요약은 비운다.
- `graphiti.remove_episode`는 쓰지 않는다. 지울 때마다 요약을 LLM으로 다시 만든다(11/14 실측: 36건 삭제에 haiku 159회, 248초).
- 계정 삭제: `remove_group`으로 그 `group_id`의 노드를 한 번에 지운다.

## 5. 읽는 경로

| 경로 | 코드 | 읽는 것 | 쓰이는 곳 |
|---|---|---|---|
| 사실 맥락 검색 (D) | `retriever.py` `GraphContextRetriever` (`graph-context-v4`) | 상대 주변의 사실 문장 | 첨삭 프롬프트의 [사실 맥락] 블록 (`purpose=context`, 어조 조정에만) |
| 말투 층 읽기 (11절 4단계) | `services/rewrite_service.py` (`STYLE_LAYER_READ`, 기본 꺼짐) | 상대 id로 저장된 말투 층 하나 (`read_style_layer`) | 첨삭의 상태 블록·설정 불일치 경고·말투 지문 — 메시지에서 다시 계산하는 대신. 낡았으면 계산으로 물러난다 |
| 설정 갱신 제안 | `persona_signals.py` | 나 → 상대 Relationship의 `speech_style`·`address_term`·`hierarchy` | `/v1/contacts/{id}/persona/suggestion` (제안일 뿐, 저장 안 함) |
| 계기·범위 단서 | `trigger.py` | 변화 시점 ±7일의 `Event`와 Relationship 사실 문장 | 말투 프로필 제안 카드의 근거 |
| 화면 | `GET /v1/contacts/{id}/graph` | 상대 주변 노드·엣지. 말투 간선(`register`)과 목표 대 관찰(`style`, 11절)은 그래프가 아니라 PostgreSQL에서 읽을 때 계산한다 | 모바일 웹 맥락 그래프 화면, PC 웹 상대 상세 |

**"상대 주변"의 범위**는 검색·계기 조회·화면이 같다(`GraphStore.neighborhood`, 질의 검색은 같은 기준의 필터). 설정 갱신 제안만 나 → 상대 방향의 Relationship 사실을 직접 읽는다(`relationship_facts`). 범위의 기준: 양 끝 중 하나가 상대 노드이거나, 상대와 이어진 `Event` 노드인 엣지. Person 이웃은 기준으로 삼지 않는다 — 사용자 노드는 모든 방에 걸쳐 있어 걸러지는 것이 없다. 상대 노드를 이름으로 못 찾으면 사실 맥락을 비운다.

### 사실 맥락 검색의 순서

1. 질의 = 상황 + 초안. 상대 노드를 `name_in_graph`로 찾는다.
2. **관계 상태 슬롯**: 상대에 닿은 Relationship 사실 중 가장 최근 3건을 질의와 무관하게 먼저 넣는다. "최근"과 프롬프트에 찍히는 날짜는 근거 메시지의 발화 시각이다(v4, 6절).
3. Graphiti 하이브리드 검색(BM25 + 임베딩, RRF)으로 `top_k × 4`건을 받는다.
4. 거른다: 상대 주변이 아닌 사실, 같은 메시지에서 나온 중복, 출처가 `as_of` 이후인 사실, 무효화된 사실(아래 방식에 따라).
5. 재정렬: 유사도 0.75 + 최근성 0.15(반감기 30일) + 원래 순위 0.10. 사건 유형(conflict·apology·refusal·promise 1.0 … status 0.75)과 중요도로 가중한다. 가중 전 점수가 1위보다 0.12 넘게 낮으면 버리되 최소 2건은 남긴다.
6. 결과 = 관계 상태 슬롯 + 상위 `GRAPH_SEARCH_TOP_K`(기본 4)건. 모델 호출은 없다.

## 6. 시간과 무효화

- 사실 엣지는 `valid_at`(성립 시각)과 `invalid_at`(무효가 된 시각)을 가진다. 둘 다 모델이 정한 값이다. 에피소드의 `valid_at`은 메시지 발화 시각이라 믿을 수 있다.
- 로컬 그래프 실측(합성 36건): 무효화된 사실 26건 중 11건이 유효해진 지 1시간 안에 무효화된 추출 부산물이었고, 지금도 참인 사실이 무효로 찍혀 있었다. 그래서 경로마다 `invalid_at`을 다르게 다룬다.

| 경로 | `invalid_at` | 시간 기준 |
|---|---|---|
| 질의 검색 | `GRAPH_INVALIDATION_MODE`: `trust`(기본, 버린다) / `artifacts`(부산물로 보이는 무효화만 무시) / `ignore` | 사실 `valid_at`, 없으면 출처 발화 시각 |
| 관계 상태 슬롯 | 보지 않는다 | 근거 메시지 발화 시각 중 가장 이른 것(최근 순). 근거를 못 찾은 사실만 `valid_at` |
| 설정 갱신 제안 | 보지 않는다 | 근거 메시지 발화 시각(`observed_at`) 순서. 없을 때만 `valid_at` |
| 계기·범위 단서 | 보지 않는다 | 출처 메시지 발화 시각만 |

`artifacts`가 부산물로 보는 경우: `invalid_at`이 `valid_at`에서 1시간 안이거나, 무효화한 메시지가 같은 대화·같은 날(KST)인 경우. 기본값을 바꿀지는 평가로 정하기로 하고 아직 정하지 않았다.

**시간 기준을 근거 메시지로 옮긴 이유 (관계 상태 슬롯, `graph-context-v4`, 11/18)**: 모델이 적은 `valid_at`은 105건 중 13건이 근거 메시지보다 정확히 9시간 늦다(10절). v3는 이 값을 먼저 써서 ① 방금(9시간 안) 말한 관계 사실이 "요청 이후"로 보여 슬롯에서 빠졌고 ② 최근 3건의 순서와 프롬프트에 찍히는 날짜가 틀어졌다. v4는 근거 에피소드의 발화 시각 중 가장 이른 것을 쓰고, 근거를 못 찾은 사실만 `valid_at`으로 물러난다 — 설정 갱신 제안의 `observed_at`과 같은 기준이다.

- **질의 검색의 재정렬은 그대로다** (`valid_at` 먼저, 없으면 출처 발화 시각). 거기서는 `as_of` 걸러내기가 이미 출처 시각으로 돌아 사실이 빠지는 일은 없다. 남는 영향은 최근성 점수(가중 0.15, 반감기 30일 — 9시간은 0.01 미만)와 프롬프트의 날짜가 하루 밀릴 수 있다는 것이다. 바꾸면 모든 D 사례의 점수·날짜가 함께 움직이므로 슬롯 수정과 섞지 않고 따로 평가해서 정한다. `artifacts` 방식의 1시간 판정(`_fact_start`)도 `valid_at`과 `invalid_at`을 짝으로 쓰므로 함께 봐야 한다.
- 여러 메시지가 근거인 사실은 **처음 말한 시각**으로 본다. 나중에 다시 확인된 사실이 "최근"으로 올라오지는 않는다 — v3(`valid_at` = 성립 시각)와 같은 뜻을 유지하려는 것이다.

## 7. 설정

| 환경 변수 | 기본 | 뜻 |
|---|---|---|
| `NEO4J_URI` | `.env.example`은 `bolt://localhost:7687` | 비면 그래프가 꺼진다 |
| `GRAPH_LLM_MODEL` | `claude-haiku-4-5` | 5.5 계열은 graphiti의 강제 tool_choice에 400 |
| `GRAPH_SEARCH_TOP_K` | 4 | 질의 검색 결과 수 |
| `GRAPH_INVALIDATION_MODE` | `trust` | 6절 |
| `GRAPH_EPISODE_MAX_ATTEMPTS` | 3 | 0이면 세지 않는다 |
| `GRAPH_RESUME_ON_START` | true | 시작 때 미수집분 잇기 |
| `GRAPH_STYLE_LAYER` | true | 말투 층을 원본에 맞춰 다시 만든다 (11절). 그래프가 꺼져 있으면 뜻이 없다 |
| `STYLE_LAYER_READ` | false | 첨삭의 상태 블록·경고·말투 지문을 저장된 말투 층에서 읽는다 (11절 4단계). 그래프와 `GRAPH_STYLE_LAYER`가 켜져 있을 때만 뜻이 있다 |
| `GRAPH_INGEST_USER_MESSAGE_CAP`, `GRAPH_INGEST_DAILY_GLOBAL_CAP` | 0 | 0이면 무제한 |
| `REGISTER_SUGGESTIONS` | true | 제안에 규칙 기반 말투 프로필을 붙인다 |
| `REGISTER_WARNINGS`, `REGISTER_STATE_BLOCK`, `REGISTER_POST_CHECK`, `STYLE_EXAMPLE_GATING` | false | 재설계의 권장 경로 (꺼져 있음) |

## 8. 파일 지도

| 파일 | 역할 |
|---|---|
| `backend/app/graph/schema.py` | 엔티티·엣지 타입, 추출 지시문 |
| `backend/app/graph/dates.py`, `episodes.py` | 상대 날짜 계산, 에피소드 본문 |
| `backend/app/graph/client.py` | Settings → Graphiti (LLM·임베더·리랭커 연결) |
| `backend/app/graph/store.py` | `GraphStore` Protocol과 `GraphitiStore`. 수집·검색 코드는 Graphiti를 직접 만지지 않는다 |
| `backend/app/graph/ingest.py` | 수집, 상한, 보류, 이어받기 |
| `backend/app/graph/retriever.py` | 사실 맥락 검색기 |
| `backend/app/graph/persona_signals.py`, `trigger.py` | 설정 갱신 제안, 계기·범위 단서 |
| `backend/app/graph/style_layer.py`, `style_projector.py` | 말투 층의 모양, 설정 + 내 메시지 → 층 (11절) |
| `backend/app/services/style_sync.py`, `contact_service.py` | 말투 층 동기화(언제 부르고 실패하면 지운다), 설정·이름 저장 |
| `backend/app/services/register_view.py`, `style_view.py` | 그래프 조회의 말투 간선과 목표 대 관찰 (요청 때 계산, 같은 관찰에서) |
| `scripts/style_layer.py` | 말투 층 전부 다시 만들기·지우기 (놓친 동기화 메우기) |
| `backend/app/ai/register*.py` | 말투 프로필 (규칙, 그래프 밖) |
| `backend/tests/test_graph*.py` | `FakeGraphStore`로 Neo4j·LLM 없이 검사 |
| `graph/` | 담당자 폴더: 스키마 문서, 질의·호칭 정답 CSV, 스파이크 보고. `graph/graphiti_p0/`는 동결된 스파이크 |
| `scripts/graph_reset.py`, `import_synthetic.py --graph`, `prepare_demo.py --graph` | 다시 만들기·합성 적재 |

## 9. 다른 문서와 어긋난 곳

코드와 맞춰 보며 찾은 것이다. 고치지는 않았다.

- `graph/graph_schema.md`: 제목이 "초안 v0"이고 코드 링크가 동결된 스파이크(`graphiti_p0/p0/schema.py`)를 가리킨다. `docs/roles/graph.md`는 이 파일을 "v1 — 11/10 확정"이라고 적는다.
- `graph/graph_schema.md`의 격리 규칙은 `group_id = "user:{user_id}"`인데, 코드는 접두 없이 `user_id`를 쓴다.
- `docs/graph-redesign-2026-11-16.md` 머리말은 "제안 (채택 전), 아직 구현하지 않았다"인데, 말투 프로필과 계기 조회는 구현돼 `REGISTER_SUGGESTIONS=true`로 켜져 있다.
- `graph/graph_schema.md`의 "검토할 질문" 네 개(관계 유형 확장, Event 날짜 속성, 호칭 연결, 그룹 대화방)는 체크되지 않은 채 남아 있다.

## 10. 실제 데이터 대조 (2026-11-17, 로컬 Neo4j)

로컬 컨테이너의 그래프를 읽기 전용 Cypher로 조회해 위 내용과 맞춰 봤다. 그래프는 셋이다: `demo`와 `eval`(같은 합성 36건을 따로 수집한 것), 그리고 UUID 사용자 하나(36건 중 7건만 수집됨). 규모가 작으므로 비율은 참고치다.

| 그래프 | 에피소드 | Person | Event | Relationship | Involved | 이름이 `RELATES_TO`인 엣지 |
|---|---|---|---|---|---|---|
| demo | 36 | 5 | 11 | 22 | 18 | 6 |
| eval | 36 | 6 | 11 | 27 | 17 | 2 |
| UUID 사용자 | 7 | 4 | 5 | 5 | 8 | 0 |

### 문서·코드와 맞는 것

- **물리 구조**: 라벨(`Entity`+`Person`/`Event`, `Episodic`), 관계 타입(`RELATES_TO`, `MENTIONS`), 속성 이름이 3절과 같다.
- **격리**: `group_id`는 접두 없는 사용자 id다. 근거 에피소드 참조 135건 중 다른 사용자 것을 가리키는 것은 없다.
- **출처**: 사실 엣지 105건 모두 `valid_at`과 근거 에피소드가 1건 이상 있고, 없는 에피소드를 가리키는 참조는 0건이다. 사실이 하나도 안 나온 에피소드, `MENTIONS`가 없는 개체도 없다.
- **에피소드**: 이름은 `c1:m01` 꼴, 본문은 4절의 형식, `valid_at`은 UTC 발화 시각이다.
- **수집 표시**: PostgreSQL의 `graph_ingested_at` 수(36·36·7)가 Neo4j의 에피소드 수와 같다. 보류된 메시지는 없다.
- **엣지 방향**: `Relationship`은 전부 Person→Person, `Involved`는 전부 Person→Event다. 자기참조 엣지는 없다.
- **인물 병합**: 같은 사람이 둘로 선 경우는 없다.
- **무효화 실측**: demo·eval의 무효화 26건 중 11건이 1시간 안에 찍혔다(demo 3, eval 8). 6절의 수치가 재현된다.
- **`participant_role`**: 43건 모두 채워졌고 닫힌 값 안이다(당사자 24, 수행자 10, 요청자 5, 관련자 4).

### 스키마·추출 규칙과 어긋난 것

- **엣지 이름 규칙 위반**: 105건 중 8건의 `name`이 `RELATES_TO`다. 추출 지시문은 이 이름을 금지한다. 내용은 대부분 사건 사실인데 사람↔사람에 붙었고("점심을 함께 먹을 것을 제안했다"), 1건은 Event→Person 방향이다. 이 엣지들은 질의 검색과 화면에는 나오지만, 이름으로 거르는 관계 상태 슬롯·설정 갱신 제안·범위 단서에서는 빠진다.
- **"한 쌍에 유효한 Relationship은 하나" 미준수**: 방향 쌍 20개 중 11개에 무효화되지 않은 Relationship이 2~4건 있다. 사건 내용이 Relationship 사실로 들어간 경우가 많다("케이크를 사가기로 했다" 류).
- **`relation_type` 흔들림**: 20쌍 중 10쌍에서 값이 둘 이상이다(예: 김준호→김민수가 family·colleague·acquaintance). 54건 중 acquaintance가 16건이다.
- **`hierarchy` 방향 오류**: 박지현(팀장)→김민수가 equal·target_higher로 찍힌 사실이 있다(맞는 값은 target_lower).
- **`valid_at` 시간대 혼재**: 105건 중 13건의 `valid_at`이 근거 메시지 시각보다 정확히 9시간 늦다. 한국 시간을 UTC로 적은 것이다. 지시문에 금지 규칙이 있는데도 남아 있다. `valid_at` 순서를 쓰는 설정 갱신 제안에서 같은 날 사실의 순서와 "언제부터" 날짜가 틀어질 수 있다. 계기 조회는 메시지 시각만 써서 영향이 없다. (11/18: 설정 갱신 제안과 관계 상태 슬롯은 근거 메시지 시각을 먼저 쓰도록 고쳤다 — 6절. 질의 검색의 재정렬만 `valid_at`을 먼저 쓴다.)
- **속성 채움률**:

| 대상 | 속성 | 채워진 수 |
|---|---|---|
| Relationship 54건 | `relation_type` | 46 (85%) |
| | `hierarchy` | 36 (67%) |
| | `speech_style` | 31 (57%) |
| | `closeness` | 15 (28%) |
| | `address_term` | 13 (24%) |
| Involved 43건 | `feeling` | 4 (9%) — 값이 감정이 아니라 발화 인용이다("못 갈 것 같아", "불참") |
| Event 27건 | `event_type` | 26 |
| | `status` | 23 |
| | `importance` | 12 (44%) — 나머지는 재정렬에서 기본값 5로 계산된다 |
| Person 15건 | `role` | 11 — 영어 값이 2건("Brother", "형 (older brother)"), 뒤쪽은 동생 김준호에게 붙은 틀린 값이다 |

### 같은 데이터를 두 번 수집한 결과의 차이 (demo vs eval)

- Person 5 vs 6: 제3자 "김준호의 어머니"가 eval에서만 Person이 됐다.
- Event는 둘 다 11개지만 이름이 다른 것이 2개다("김준호의 어머니 생신" vs "어머니 생신", "테스트" vs "점심 식사").
- 같은 사건의 `event_type`이 다르다: "대시보드 개편"이 promise / status, "주간보고 초안 공유"가 schedule / request.
- 같은 발화의 호칭이 demo에는 "팀장"과 "팀장님" 둘로, eval에는 "팀장님"으로만 들어갔다.
- 이서연이 김민수를 부른 "민수님"은 eval에만 있다.

### 읽는 경로에 주는 영향

- **설정 갱신 제안**은 실제 데이터에서도 의도대로 읽힌다. demo의 김민수→이서연은 10/07 반말 → 10/17 존댓말 → 10/21 존댓말·'파트장님' 순이다. 다만 호칭은 쌍당 1~2건뿐이라 사실 1건에 기대는 제안이 된다.
- **재정렬의 중요도 가중**은 Event의 절반 이상에서 기본값으로 돈다.
- **UUID 사용자**는 36건 중 29건이 미수집으로 남아 있다(보류·실패 횟수 0). 수집이 중간에 멈춘 상태다.

## 11. 말투 층 (2026-11-18, 1~4단계 — 쓰고 맞추고, 조회·화면에 목표 대 관찰, 첨삭 경로가 읽기까지)

사건 그래프 위에 얹는, **코드가 규칙으로 쓰는** 층이다. 상대마다 목표(저장된 설정)와 관찰(메시지에서 계산한 말투·호칭·말버릇)을 나란히 둔다. 모델을 부르지 않는다. 모양은 `graph/style_layer.py`, 읽고 쓰기는 `graph/style_projector.py`·`GraphitiStore`.

```mermaid
flowchart LR
  C[StyleContact 상대] -->|HAS_TARGET| T[StyleTarget 목표: 설정의 축·호칭·버전]
  C -->|HAS_REGISTER| R1[StyleRegister 말투 구간]
  C -->|HAS_REGISTER| R2[StyleRegister 호칭 구간]
  C -->|HAS_VOICE| V[StyleVoice 말버릇]
  C -->|HAS_GAP| G[StyleGap 목표와 관찰의 차이]
  C -->|SAME_AS| P[Entity:Person 사건 그래프의 상대]
  R1 -->|TRIGGERED_BY| E[Entity:Event 계기 사건]
```

- **원본이 아니다.** 원본은 PostgreSQL(설정은 `persona_versions`, 관찰은 메시지)이고, 층은 상대 단위로 통째로 다시 만드는 사본이다. 고쳐 쓰지 않는다.
- **격리**: 모든 노드에 `:Style` 라벨과 `group_id`·`contact_id`·`build_id`. Graphiti의 질의는 `Entity`·`Episodic`만 보므로 수집·검색에 섞이지 않는다. `remove_group`(계정 삭제)은 라벨 없이 지우므로 층도 함께 사라진다.
- **바꾸는 순서**: 새 층을 `ready=false`로 다 쓴 뒤 켜고, 그다음 옛 층을 지운다. 읽기는 `ready=true`만 본다.
- **싣지 않는 것**: 대화 본문(근거는 메시지 id), 설정의 자유 입력(`notes`·선호·금지 표현), 계기 사건의 이름(간선으로만 잇는다 — 사건이 지워지면 계기도 사라진다).
- **차이 규칙**은 `ai/register_gap.py` 한 곳이다. 첨삭 응답의 경고 문장도 같은 규칙에서 나온다.
- **확인**: 단위 테스트(`tests/test_graph_style_layer.py`)와, 로컬 Neo4j에 임시 group으로 쓰고 되읽기·통째 바꾸기·사건 삭제 뒤 계기 사라짐·`remove_group` 12항목.
- **동기화(2단계)**: 원본이 바뀌면 그 상대의 층을 다시 만든다. 언제 부르고 실패하면 어떻게 하는가는 `services/style_sync.py`(`StyleLayerSync`) 한 곳이다. `GRAPH_STYLE_LAYER`(기본 켜짐)를 끄거나 그래프가 없으면 만들지 않고 아무 일도 하지 않는다.

  | 변화 | 거는 곳 | 어떻게 |
  |---|---|---|
  | 가져오기가 메시지를 저장 | `ImportService._index_job`의 끝 | 뒤에서 도는 묶음 생성 태스크 안 (요청은 `IMPORT_INDEX_WAIT_SECONDS`까지만 기다린다) |
  | 그래프 수집이 끝남·사용자 그래프를 통째로 지움 | `GraphIngestService.on_graph_changed` (`_run`, `reset`) | 수집 태스크 안. 에피소드가 들어간 상대만 — 계기·`SAME_AS`가 이때 붙는다 |
  | 대화방 삭제 | `ImportService.delete_conversation` | 요청 안, DB 삭제 뒤 |
  | 화자 제외·역할 고치기 | `ImportService.set_speaker_role(s)` | 요청 안, 역할을 바꾼 직후 (묶음 다시 만들기가 끝에서 한 번 더) |
  | 설정 저장·상대 이름 변경 | `ContactService.save_persona`·`update` | 뒤에서 (`StyleLayerSync.schedule`) — 저장 응답이 Neo4j를 기다리지 않는다 |
  | 상대 삭제 | `DeletionService.delete_contact` | 요청 안, 상대 행을 지운 뒤 층을 지운다 |
  | 계정 삭제 | `remove_group` | 층도 함께 지워진다 |

- **실패했을 때**: 다시 만들지 못하면 낡은 층을 남기지 않고 **지운다**(층이 없는 것은 안전하다). 지우기도 실패하면 예외의 종류만 삭제 응답에 남긴다 — 대화방은 `graph_error`, 상대는 `graph_errors`의 `style_layer: <종류>`. 본래 작업(가져오기·저장·삭제)은 실패하지 않는다.
- **놓친 동기화**: 서버가 죽거나 종료 대기(`SHUTDOWN_GRACE_SECONDS`)를 넘겨 끊긴 다시 만들기는 `scripts/style_layer.py --user <id|username> [--contact <별칭>] [--dry-run] [--remove]`가 메운다(전부 다시 만들기, 모델 호출 없음). 가져오기 쪽은 `resume_indexing`이 작업을 다시 돌리며 함께 메운다. 삭제 응답에 `style_layer`가 남은 상대의 층은 `--remove --contact <상대 id>`로 지운다.
- **끌 때**: `GRAPH_STYLE_LAYER=false`로 두면 있던 층이 낡은 채 남는다 — 끄기 전에 `--remove`로 지운다. 플래그가 꺼져 있으면 스크립트는 다시 만들기를 거절한다.
- **확인(2단계)**: `tests/test_graph_style_sync.py`(변화 뒤 층·삭제 뒤 흔적 없음·쓰기 실패·꺼짐·서버 배선), 로컬 Neo4j에 임시 group으로 가져오기 → 설정 저장 → 대화방 삭제(층의 노드에 지운 대화의 id·호칭 없음) → 상대 삭제(`:Style` 노드 0) 11항목.
- **조회·화면(3단계)**: `GET /v1/contacts/{id}/graph`의 `style`이 목표 대 관찰을 돌려준다 — 목표(축·호칭·버전), 말투·호칭 구간(한국 시간 날짜, 근거 메시지 id 최대 5개, 계기 사건), 말버릇, 차이, 근거 메시지 수, 계산한 시각. 모양은 `docs/api.md`. 화면은 PC 웹 상대 상세의 "목표 대 관찰" 구역(`js/views/style-panel.js`)과 모바일 웹 맥락 그래프 화면의 카드(`mobile.js styleCard`)이고, 응답을 줄과 상태로 푸는 순수 로직은 둘이 `js/lib/style.js` 하나를 쓴다.
  - **저장된 층을 읽지 않는다.** `services/style_view.py`가 요청 때 계산한다: 같은 응답의 `register`가 쓰는 관찰(`services/register_view.py`의 `RegisterObservation` — 한 번 읽은 내 메시지·프로필·계기)에 지금의 설정(`latest_persona`)을 얹어, 층을 쓰는 쪽과 같은 `assemble_style_layer`로 묶는다.
  - **왜**: ① 층은 놓친 동기화로 낡을 수 있다. ② 설정 저장은 층을 뒤에서 다시 만든다 — 저장 직후의 조회가 층을 읽으면 옛 목표가 보인다. ③ `register`는 읽을 때 계산하므로, 낡은 층을 옆에 놓으면 한 응답이 서로 다른 구간·다른 계기를 말한다. 같은 객체에서 둘을 만들면 그럴 수 없다(따로 두 번 계산하는 것도 그 사이의 변화·한쪽만 실패하는 계기 조회로 어긋날 수 있어 한 번만 읽는다).
  - **어긋날 수 있는 경우와 처리**: 내 메시지를 읽다 실패하면 `register`와 `style`을 **함께** 뺀다(목표만 내보내면 "관찰 없음"으로 읽힌다). 설정 읽기·말버릇 계산만 실패하면 `style`만 빠진다. `REGISTER_SUGGESTIONS=false`면 `register`만 빠진다 — `style`은 `GRAPH_STYLE_LAYER`를 따른다. 투영기(`build`)는 uuid 없는 계기를 층에 잇지 못해 빼지만 조회는 `register`와 맞추려고 그대로 보인다(실제 저장소는 uuid를 늘 준다).
  - **치르는 값**: Neo4j의 층과 화면이 다를 수 있고(층이 낡았을 때) 그 사실은 화면에 보이지 않는다. 둘을 견주어 알려 주는 도구도 없다 — 의심되면 `scripts/style_layer.py`로 다시 만든다. `built_at`은 층을 쓴 시각이 아니라 계산한 시각이다. 조회마다 설정 1회 읽기와 말버릇 계산이 더 든다(Neo4j 질의는 늘지 않는다).
  - **확인(3단계)**: `tests/test_contact_graph_style.py`(모양, `register`와 같은 구간·계기, 층을 쓰는 `build`와 같은 내용, 낡은 층이 있어도 원본을 따름, 꺼짐·없음·실패), `web/tests/style.test.js`. 화면은 고정 응답을 주는 임시 서버로만 그려 봤다(실제 서버·Neo4j에 붙여 보지 않았다).
- **첨삭 경로가 층을 읽는다(4단계, `STYLE_LAYER_READ` — 기본 꺼짐)**: 켜면 첨삭 요청이 상태 블록·설정 불일치 경고·말투 지문을 만들 때 내 메시지 500건을 다시 읽어 계산하는 대신 **상대 id로 저장된 층을 한 번 읽는다**(`RewriteService.observe` → `_style_layer`). Neo4j의 층을 읽는 첫 코드다. 꺼져 있으면 층을 읽지 않고 프롬프트·응답이 예전과 글자까지 같다.
  - **같은 글자가 나오는 이유**: 층에서 프로필을 되살려(`graph/style_layer.py profile_from_layer`) 계산한 프로필에 쓰던 **같은 함수**(`render_state_block`, `persona_register_warnings`)에 넘긴다. 말투 지문은 층의 `voice` 줄을 계산 경로와 같은 `voice_block_text`로 묶는다. 층에만 있는 표현(두 값 상태의 단계 순서, 호칭 구간 끝에 덧붙인 후보 호칭)은 되살릴 때 프로필의 모양으로 돌려놓는다. 되살린 프로필이 계산한 프로필과 다른 것은 구간의 근거 id가 최근 50개뿐이라는 점 하나이고, 세 기능은 그 값을 읽지 않는다.
  - **층의 모양 보강**: `StyleContact.source_messages` — 층을 만들 때 이 상대에게 보낸 내 메시지 전체 수(관찰의 500건 상한을 적용하기 전). 낡음 판정에 쓴다. 본문도 자유 입력도 아니다(건수). 이 속성이 없는 예전 층은 "모름"으로 읽혀 쓰이지 않는다 — `scripts/style_layer.py --user <id>`로 한 번 다시 만들면 채워진다.
  - **낡은 층은 쓰지 않는다** (`stale_reason`, 하나라도 다르면 메시지에서 계산하는 예전 경로로 물러난다):

    | 견주는 것 | 어긋나는 경우 |
    |---|---|
    | 층의 목표 버전(`target.version`) = 이번 요청이 쓰는 설정 버전 (설정이 없으면 목표도 없어야 한다) | 설정을 저장했는데 뒤에서 도는 다시 만들기가 아직 안 끝남 · 요청이 옛 `persona_version`을 지정 |
    | 층의 `source_messages` = 지금의 내 메시지 수 (`contact_stats` 집계 질의 — 본문을 읽지 않는다) | 가져오기가 메시지를 저장했는데 다시 만들기 전 · 놓친 동기화 · 예전 층(속성 없음) |
    | 층의 이름 = 상대의 지금 별칭 | 이름을 바꿨는데 다시 만들기 전 (별칭의 이름이 호칭·호격 판정에 쓰인다) |

    층이 없거나 읽기가 실패해도 물러난다(로그에는 예외의 종류만). **요청에 `as_of`가 있으면(평가) 층을 읽지 않는다** — 층은 "지금"의 사본이라 그 시점 이전만 본 프로필을 줄 수 없다. `GRAPH_STYLE_LAYER`가 꺼진 구성도 읽지 않는다(맞추지 않는 층은 낡은 것이다).
  - **알아채지 못하는 낡음(한계)**: 내 메시지 수가 같은 채로 내용이 바뀐 경우 — 같은 수를 지우고 넣었거나, 화자 역할을 맞바꿨는데 양쪽 수가 같은 경우. 이런 변화는 요청 안에서 층을 다시 만들지만(동기화 표), 그 다시 만들기가 실패하고 지우기까지 실패했을 때만 낡은 층이 남는다. 메시지 시각까지 견주면 줄일 수 있으나 상대 단위 집계에 그 값이 없어 넣지 않았다.
  - **실행 기록**: 층에서 읽어 만든 결과는 `retrieval_version` 끝에 `+style-layer`가 붙는다(열 200자, 가장 긴 조합에 붙여도 100자 안팎). 응답 스키마와 멱등 해시는 바뀌지 않았다.
  - **예시 걸러내기(`STYLE_EXAMPLE_GATING`, `ai/retrieval/vector.py`)는 옮기지 않았다.** 층에 필요한 값(현재 구간의 시작·이전 구간·두 값 상태)은 다 있다. 옮기지 않은 이유: ① 검색기는 워크플로 안에서 `as_of`만 받고 층·설정 버전을 받지 않는다 — 옮기면 층을 두 번 읽거나 검색기 규약을 바꿔야 한다. ② 걸러내기는 덧붙이는 블록이 아니라 **어떤 예시를 고르는가**를 바꾼다. 알아채지 못한 낡음이 예시 선택을 조용히 바꾸면 결과에서 원인을 찾기 어렵다. ③ 평가는 늘 `as_of`를 쓰므로 층 경로를 타지 않아 견줄 수단이 없다. 그래서 걸러내기를 켠 서버는 `STYLE_LAYER_READ`를 켜도 요청마다 내 메시지를 한 번 읽는다.
  - **확인(4단계)**: `tests/test_style_layer_read.py` — 같은 데이터로 계산 경로와 층 경로를 돌려 **프롬프트·블록·경고가 글자까지 같고** 다른 것은 `+style-layer` 표시뿐임을 본다(c3 대화 × 설정 4가지, 합성 데이터의 모든 상대 × 설정 없음·있음, 두 값 상태·후보 호칭·근거 id 상한을 넘는 구간·알 수 없음만 있는 메시지). 층은 Neo4j에 넣는 속성 사전을 거쳐 되읽는다. 낡음·없음·읽기 실패·`as_of`·꺼짐도 본다. 실제 Neo4j에는 임시 group으로 쓰고 되읽어 같은 층·같은 블록·경고·지문, 속성 없는 예전 층의 낡음 판정까지 24항목을 확인하고 지웠다. **실제 모델로는 돌리지 않았다**(아래 평가 계획).
- **평가 계획(4단계, 아직 실행하지 않음)**: 사례는 5개(dev 4 + test 1)다. `evals/run_eval.py`는 워크플로를 직접 돌려 서비스가 붙이는 블록이 들어가지 않으므로 `--service-blocks computed|layer`와 `--ignore-as-of`를 더했다(층은 `as_of`가 있으면 읽히지 않는다). 명령은 컨테이너 기준이고 아래의 `RUN`은 `MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps <-e …> -v "C:/Users/gkfkd/dev/persona-ize:/repo" -w /repo backend python evals/run_eval.py`다.
  1. **층 경로 = 계산 경로 (모델 호출 0회)**: `-e DATABASE_URL= -e ANTHROPIC_API_KEY= -e VOICE_FINGERPRINT=true -e REGISTER_WARNINGS=true`를 주고 `RUN --provider fake --embedding fake --prompt rewrite-v5 --conditions B,C --user eval-layer --ignore-as-of --service-blocks computed --out evals/results/layer-a.csv`, 같은 명령을 `--service-blocks layer --out …/layer-b.csv`로 한 번 더. 두 CSV의 `register_block`·`voice_block`·`warnings`·`context_facts`가 같고 `retrieval_version`만 `+style-layer`로 다르면 모델에 가는 글자가 같다. `layer` 실행의 끝줄 "말투 층에서 읽은 실행 10/10"도 본다.
     - `DATABASE_URL=`(빈 값)은 메모리 저장소다. 개발 DB에 사용자·설정을 남기지 않으려는 것이다 — 남기면 서버가 다음 시작 때 그 사용자의 미수집 메시지를 haiku로 수집한다(`GRAPH_RESUME_ON_START`). Neo4j에는 그 사용자의 층이 남으므로 끝에 지운다: Neo4j Browser에서 `MATCH (n {group_id: "eval-layer"}) DETACH DELETE n`. B·C만 돌리므로 그래프 수집은 일어나지 않는다.
     - 11/18에 이 두 명령을 그대로(임시 사용자 이름으로) 돌려 봤다: 층에서 읽은 실행 10/10, 두 CSV의 차이는 `retrieval_version`뿐, 지문이 든 행 5·경고가 든 행 2. 끝나고 Neo4j의 임시 group을 지웠다.
  2. **실제 Opus로 분포 확인 (선택)**: 1이 같으면 프롬프트가 같으므로 남는 차이는 표본 변동뿐이다. 그래도 보려면 1의 두 명령에서 `-e ANTHROPIC_API_KEY=`와 `--embedding fake`를 빼고 `--provider anthropic --conditions C --repeat 3`으로 — 5사례 × 3회 × 2경로 = **Opus 30회**(검증 실패로 한 번 다시 만드는 경우까지 최대 60회). 최소로는 `--repeat 1`의 10회. 사실 검증 통과율·상태 분포·경고가 두 경로에서 같은지만 본다. `--ignore-as-of` 때문에 사례 날짜 이후의 대화도 보이므로 이 수치를 평소 평가와 견주지 않는다.
  3. **B의 수정(v3 → v4)이 D에 주는 영향**: 먼저 모델 없이 본다 — 수정 직전 코드를 따로 꺼내(`git worktree add ../persona-ize-v3 2abc5b7~1`) 그 폴더와 지금 폴더를 각각 `/repo`로 걸고 `RUN --provider fake --conditions D --out …`(두 쪽 모두 `-e`와 `--service-blocks` 없이, 개발 DB의 `eval` 사용자로). CSV의 `context_facts`·`context_msg_ids`와 원시 jsonl의 `retrieved[].sent_at`(프롬프트에 찍히는 날짜)을 견준다. 달라진 사례가 없으면 프롬프트가 같으므로 실제 호출은 필요 없다. 달라진 사례만 `--provider anthropic --conditions D --repeat 3 --case <달라진 사례>`를 두 폴더에서 — 많아야 5사례 × 3회 × 2 = **Opus 30회**(최대 60회). `context_hit`·`warning_hit`·사실 검증 통과율을 본다.
     - **미리 확인**: D 실행은 `eval` 사용자의 미수집 메시지를 haiku로 수집한다. 수집이 끝난 상태(10절: 36/36)인지 먼저 본다 — `MATCH (e:Episodic {group_id: "eval"}) RETURN count(e)`가 메시지 수와 같아야 하고, 실행 첫 줄에 "그래프 에피소드 새로 0"이 찍혀야 한다. 개발 DB가 최신 마이그레이션 전이면 실행이 실패할 수 있다(확인하지 못했다).
     - 사례의 `as_of`는 그날 끝(한국 시간)이라, 빠지던 사실이 돌아오는 경우는 그날 15시 이후에 말한 관계 사실뿐이다. 그보다 흔할 변화는 최근 3건의 순서와 날짜(15시~24시에 말한 사실의 날짜가 하루 당겨진다)다. 실시간 요청(지금 기준)에서는 방금 9시간 안의 관계 사실이 모두 해당한다 — 평가 사례로는 이 경우가 드러나지 않는다.
  - 합계: 필수는 모델 호출 0회(1, 그리고 3의 앞부분). 실제 모델까지 보면 Opus 최대 60회(다시 만들기까지 120회), haiku 0회(수집이 끝나 있을 때). 실행 전에 Console 한도를 확인한다.
- **남은 것**: 4단계는 기본 꺼짐이고 실제 모델·실제 규모의 대화로 켜 보지 않았다(읽기 시간이 메시지 500건 계산보다 얼마나 빠른지도 재지 않았다). 문체 예시 걸러내기와 제안 카드·조회 화면은 여전히 메시지에서 계산한다. 설정 화면의 격식 2단계('편한 존댓말')와 차이 규칙(`level_of_formality`: 2단계 = 반말)이 어긋나 있다 — 화면은 규칙이 본 대로 "2단계(반말)"라고 적는다. PC 웹 상대 상세의 구역은 말투 설정을 저장하면 다시 읽지만 대화방을 지운 뒤에는 새로 고쳐야 한다. 합성 적재·`prepare_demo.py`처럼 저장소를 직접 부르는 스크립트의 설정 저장은 층을 맞추지 않는다(수집이 뒤따르면 그때 맞춰지고, 아니면 `style_layer.py`). 워커가 여럿이면 다시 만들기 잠금이 프로세스 사이를 막지 못한다(워커 1개 전제).
