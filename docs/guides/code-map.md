# 코드 정리 페이지

발표 자료에서 말씀드린 기능이 실제로 코드의 어느 부분에서 실행되는지 정리한 표입니다. 대회에서 받은 양식(발표 페이지, 파일명, 실행 부분 라인, 코드 설명)에 맞춰 작성했습니다.

먼저 읽는 법을 말씀드리겠습니다.

- 발표 페이지는 최종 발표 자료(34쪽)의 쪽 번호입니다. 표지와 목차(1~2쪽), 문제 정의와 제안(3~7쪽), 장을 나누는 간지(8·12·26쪽), 기대효과(32쪽), 참고 문헌(33쪽), 마지막 인사(34쪽)는 바로 이어지는 코드가 없어서 표에서 뺐습니다.
- 슬라이드 13~30쪽 제목 아래에 작게 적어 둔 코드 위치 줄과 이 표의 경로는 같은 것을 가리킵니다. 슬라이드에는 폴더와 파일 이름까지만 적었고, 이 표에는 함수 이름과 줄 번호까지 적었습니다.
- 실행 부분 라인에는 함수나 클래스 이름과, 그 정의가 시작하고 끝나는 줄을 적었습니다. 코드가 바뀌어 줄이 밀리면 `python3 scripts/code_map.py --fix`로 다시 맞출 수 있고, 같은 검사가 pytest에서도 돌아가서 줄이 어긋난 채로는 테스트가 통과하지 않습니다. 이름만 있고 줄 번호가 없는 칸은 Swift나 JS 파일이고, `—` 표시는 폴더나 문서라서 줄을 적지 않은 칸입니다.
- 경로는 저장소 최상위 폴더 기준입니다. 직접 실행해 보시려면 [심사위원용 실행 안내](reviewer-guide.md)를 참고해 주세요.

## 첨삭 요청 하나가 처리되는 순서

표를 보시기 전에 전체 흐름을 한 번 말씀드리면 이렇습니다. 사용자가 PC 웹, 모바일 웹, 아이폰 키보드 중 어디서든 초안을 보내면 같은 FastAPI 서버의 첨삭 API가 받습니다. 첨삭 서비스는 상대가 본인 것인지 확인하고, 쌓인 기억을 보고 조건(A~D)을 고르고, 오늘 사용량을 먼저 예약한 뒤 에이전트를 실행합니다. 에이전트는 LangGraph로 단계를 고정해 두어서 분석, 검색, 프롬프트 조립, 생성, 검증 순서로만 움직입니다. 검증은 규칙, 판정 모델, 말투·호칭 점검 순서로 진행하고, 통과하면 추천 문장 하나를 돌려드립니다. 통과하지 못하면 걸린 이유를 붙여 한 번만 다시 쓰고, 그래도 안 되면 원문을 그대로 돌려드립니다. 어느 경우든 메시지를 대신 보내지는 않습니다.

## 9~11쪽 사용자 흐름과 시연

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 9 사용자·에이전트 흐름 | `backend/app/web/js/views/import.js` | — | 사용자 흐름 1단계인 대화 가져오기 화면입니다. 카카오톡에서 내보낸 txt나 csv 파일을 올리면 미리보기로 화자 목록을 보여 드리고, 누가 본인인지 고른 뒤 저장합니다. |
| 9 사용자·에이전트 흐름 | `backend/app/web/js/views/compose.js` | — | 사용자 흐름 2~4단계인 PC 웹 첨삭 화면입니다. 상대를 고르고 초안을 쓰면 첨삭 API를 부르고, 추천 문장과 지킨 항목, 주의 상자를 함께 보여 드립니다. 복사 버튼만 있고 전송 기능은 일부러 넣지 않았습니다. |
| 9 사용자·에이전트 흐름 | `backend/app/api/routes/rewrites.py` | `create_rewrite` 87–96 | 세 화면이 모두 부르는 첨삭 API입니다. 로그인한 세션에서 사용자를 정하고, 요청 본문에 사용자 id가 들어 있어도 쓰지 않습니다. |
| 10 시연 도입 | `backend/app/web/mobile.js` | — | 모바일 웹(`/m`) 화면입니다. 첨삭, 상대별 맥락 그래프, 이력을 한 파일에서 그립니다. 조건이나 소요 시간 같은 평가용 값은 계정 탭에서 "실험용 값 보기"를 켰을 때만 보입니다. |
| 10 시연 도입 | `apps/ios/App/ComposeView.swift` | `ComposeView` | 아이폰 앱의 첨삭 화면입니다. 보내는 사람, 받는 사람을 고르고 "나에게 맞추기"를 누르면 같은 서버의 첨삭 API를 부릅니다. |
| 10 시연 도입 | `apps/ios/App/ContactGraphView.swift` | `ContactGraphView` | 아이폰 앱에서 상대와 관련된 중요한 일을 고리와 달별 타임라인으로 보여 주는 화면입니다. 그래프에 쌓인 사건을 사용자가 직접 확인할 수 있게 했습니다. |
| 10 시연 도입 | `apps/ios/Keyboard/KeyboardController.swift` | `KeyboardController` | 아이폰 보조 키보드입니다. 카카오톡 입력창에 쓴 글을 그대로 첨삭받고, 사용자가 고른 문장만 입력창에 넣어 드립니다. 전송 버튼은 사용자가 직접 누릅니다. |
| 11 시연 | `scripts/demo_check.py` | `main` 1019–1050 | 시연 영상의 순서(가입, 대화 가져오기, 첨삭 B·C·D, 말투 제안, 이력, 계정 삭제)가 끝까지 이어지는지 모델 호출 없이 30단계로 확인하는 스크립트입니다. 시연 대본을 바꾸면 이 파일도 같이 고칩니다. |

## 13쪽 전체 아키텍처

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 13 전체 아키텍처 | `docker-compose.prod.yml` | — | 운영 서버 구성입니다. AWS 서울 EC2 한 대에서 Docker Compose로 Caddy, 백엔드, PostgreSQL 16, Neo4j 5, 백업을 띄우고, 바깥에는 Caddy의 80·443 포트만 열어 두었습니다. |
| 13 전체 아키텍처 | `backend/app/main.py` | `create_app` 141–208 | 백엔드인 FastAPI 서버 하나를 만드는 곳입니다. 첨삭, 가져오기, 관리자 API와 웹 화면을 모두 이 서버 하나가 맡고, 첨삭 에이전트(LangGraph)도 이 서버 안에서 돕니다. |
| 13 전체 아키텍처 | `backend/app/api/deps.py` | `build_state` 186–266 | 서버가 시작할 때 저장소(PostgreSQL 또는 메모리), 임베딩 모델, 그래프, 판정 모델을 설정에 맞춰 골라 연결합니다. 그래프 주소가 비어 있으면 그래프 없이도 서버가 뜹니다. |
| 13 전체 아키텍처 | `backend/app/core/middleware.py` | `build_middleware` 409–441 | 모든 요청이 지나가는 관문입니다. 요청 id, 보안 헤더, Host 검사, IP별 요청 제한, 본문 크기 제한을 순서대로 붙입니다. |
| 13 전체 아키텍처 | `backend/app/api/routes/admin.py` | — | 관리자 화면(`/v1/admin`)용 API입니다. 사용량, 비용 어림, 재생성 비율, 그래프 수집 상태를 집계하고, 관리자가 아니면 403으로 막습니다. |

## 14쪽 에이전트의 구성 (모델 + 하네스)

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 14 에이전트 구성 | `backend/app/ai/providers/anthropic_provider.py` | `AnthropicProvider.generate` 36–77 | 모델 넷 중 문장을 쓰는 Claude Opus 5.5를 부르는 곳입니다. 고친 문장과 지킨 항목을 정해진 형식(구조화 출력)으로 받고, 응답·거절·장애를 서로 다르게 돌려줍니다. |
| 14 에이전트 구성 | `backend/app/ai/judge.py` | `TransformersJudge` 109–168 | 저희가 직접 학습한 판정 모델(judge-v7)을 불러와 원문과 고친 문장의 뜻이 같은지 봅니다. 서버 CPU에서 돌고, 이 단계에서는 데이터를 밖으로 보내지 않습니다. |
| 14 에이전트 구성 | `backend/app/graph/client.py` | `GraphAnthropicClient` 48–51 | 대화에서 사람, 사건, 약속을 뽑아 그래프로 정리하는 Claude Haiku를 연결합니다. 어떤 Haiku를 쓸지는 `GRAPH_LLM_MODEL` 설정으로 정하고, Graphiti가 넘기는 값 중 지금 SDK에 없는 인자는 떼고 보냅니다. |
| 14 에이전트 구성 | `backend/app/ai/embeddings.py` | `LocalE5Embedder` 30–65 | 과거 표현을 찾을 때 쓰는 e5-small 임베딩 모델입니다. 서버 안에서 문장을 384차원 벡터로 바꾸고, 질의에는 `query:`, 저장할 문장에는 `passage:`를 앞에 붙입니다. |
| 14 에이전트 구성 | `backend/app/ai/workflow.py` | `RewriteWorkflow` 220–621 | 네 모델을 둘러싼 하네스, 곧 첨삭 에이전트 본체입니다. 다음에 무엇을 할지는 모델이 아니라 이 클래스의 코드가 정합니다. 흐름, 맥락, 안전장치를 어떻게 나눴는지는 15쪽부터 하나씩 말씀드립니다. |

## 15~16쪽 하네스 ① 흐름

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 15 흐름 | `backend/app/services/rewrite_service.py` | `RewriteService._rewrite` 347–426 | 첨삭 서비스의 본체입니다. 상대가 본인 것인지 확인하고, 조건을 정하고, 사용량을 예약한 뒤 에이전트를 실행하고 결과를 이력에 저장합니다. |
| 15 흐름 | `backend/app/services/rewrite_service.py` | `RewriteService.resolve_auto` 200–214 | 조건을 자동으로 고르는 부분입니다. 이 상대의 메시지가 그래프에 한 건이라도 들어가 있으면 D, 가져온 대화로 만든 묶음이 있으면 C, 상대 설정만 있으면 B, 아무것도 없으면 A로 정합니다. |
| 15 흐름 | `backend/app/prompts/rewrite-v6` | — | 15쪽 그림의 "rewrite-v6" 프롬프트 원문입니다. 프롬프트는 코드와 떼어 버전별 폴더로 두었고, 평가할 때는 예전 버전도 그대로 다시 돌려 볼 수 있습니다. |
| 16 흐름 상세 | `backend/app/ai/workflow.py` | `RewriteWorkflow._build_graph` 248–266 | 노드 7개(analyze, retrieve, compose, generate, validate, recommend, fallback)와 갈림길 2개를 LangGraph 상태 그래프로 잇는 곳입니다. |
| 16 흐름 상세 | `backend/app/ai/workflow.py` | `RewriteWorkflow._analyze` 282–289 | 1번 analyze 노드입니다. 초안에서 지켜야 할 항목을 뽑고 이번 요청에 쓸 페르소나를 정합니다. |
| 16 흐름 상세 | `backend/app/ai/workflow.py` | `RewriteWorkflow._retrieve_safely` 602–621 | 2번 retrieve 노드가 쓰는 검색 함수입니다. 검색에 장애가 나도 요청을 실패시키지 않고 예시 없이 이어 갑니다. |
| 16 흐름 상세 | `backend/app/ai/workflow.py` | `RewriteWorkflow._generate` 326–375 | 4번 generate 노드입니다. Claude Opus 5.5를 부르고, 두 번째 시도라면 앞선 출력과 걸린 항목을 프롬프트에 붙여 다시 쓰게 합니다. |
| 16 흐름 상세 | `backend/app/ai/workflow.py` | `_after_generate` 167–173 | generate 뒤의 갈림길입니다. 모델이 거절했으면 한 번 더, 장애가 났으면 다시 부르지 않고 원문 유지로 보냅니다. 상태만 보고 정하는 순수 함수라서 모델이 다음 단계를 고를 수 없습니다. |
| 16 흐름 상세 | `backend/app/ai/workflow.py` | `_after_validate` 176–188 | validate 뒤의 갈림길입니다. 통과하면 추천으로, 실패하면 기회가 남았을 때만 다시 쓰기로, 기회가 없으면 원문 유지로 보냅니다. 기회는 처음 한 번과 다시 쓰기 한 번, 모두 두 번입니다. |
| 16 흐름 상세 | `backend/app/ai/workflow.py` | `RewriteWorkflow.run` 268–278 | 에이전트를 실행하는 함수입니다. 상태에 초안과 대화 원문이 들어 있어서 체크포인터를 붙이지 않았고, LangSmith 추적도 쓰지 않습니다. |

## 17~18쪽 하네스 ③ 기억

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 18 기억 상세 ① 파싱 | `backend/app/importers/__init__.py` | `detect_format` 82–112 | 올린 파일이 카카오톡(txt·csv), 텔레그램(result.json), 붙여넣기 중 무엇인지 알아냅니다. 이후 `parse_import`가 하나의 공통 형식으로 바꿉니다. |
| 18 기억 상세 ① 파싱 | `backend/app/importers/kakao.py` | `parse_kakao` 202–205 | 카카오톡 내보내기 파일을 읽습니다. 안드로이드, iOS, PC 버전마다 날짜 줄 모양이 달라서 각각 맞춰 읽습니다. |
| 18 기억 상세 ② 개인정보 가림 | `backend/app/importers/pii.py` | `mask_pii` 174–182 | 저장하기 전에 이메일, 주민번호, 카드, 전화, 계좌 번호를 `[전화번호]` 같은 표시로 바꿉니다. 이름과 주소는 아직 가리지 못합니다. |
| 18 기억 상세 ③ 저장·중복 제거 | `backend/app/services/import_service.py` | `ImportService.import_parsed` 298–375 | 누가 본인인지 지정하고, 본문 해시로 이미 올린 메시지를 걸러서 저장합니다. 요청 안에서는 여기까지만 하고, 색인과 그래프 수집은 뒤에서 따로 돌립니다. |
| 18 기억 상세 ④ 묶음 색인 | `backend/app/ai/episodes.py` | `build_episodes` 42–75 | 본인이 연달아 보낸 메시지와 바로 앞 대화 최대 3개를 한 묶음으로 만듭니다. 묶음은 6건이나 600자마다 끊고, 이 묶음이 조건 C의 검색 단위입니다. |
| 18 기억 상세 ④ 묶음 색인 | `backend/app/services/import_service.py` | `ImportService._index_job` 572–606 | 묶음을 e5-small로 임베딩해 pgvector에 저장하는 뒷단 작업입니다. 서버가 도중에 멈추면 다음 시작 때 `resume_indexing`이 이어받습니다. |
| 18 기억 상세 ⑤ 그래프 수집 | `backend/app/graph/ingest.py` | `GraphIngestService.ingest_user` 238–262 | 가져온 메시지를 사용자별 잠금 아래 시간 순서대로 하나씩 Graphiti에 넣습니다. 하루 수집 한도도 여기서 지키고, 한도가 모자라면 최근 메시지부터 넣습니다. |
| 18 기억 상세 ⑤ 그래프 수집 | `backend/app/graph/dates.py` | `annotate_relative_dates` 131–142 | "내일", "다음 주 화요일" 같은 말을 보낸 날짜 기준의 실제 날짜로 미리 계산해 붙입니다. 날짜 계산을 모델에 맡기지 않으려고 넣었습니다. |
| 18 기억 상세 ⑤ 그래프 수집 | `backend/app/graph/schema.py` | `Event` 20–44 | 그래프에 만들 수 있는 노드 종류를 사람(Person)과 사건(Event)으로 고정해 둔 스키마입니다. 모델이 아무 종류나 만들지 못하게 했습니다. |
| 18 기억 상세 ⑥ 말투 프로필 | `backend/app/ai/register.py` | `classify_sentence` 290–329 | 문장 끝 어미를 보고 합쇼체, 해요체, 반말 중 무엇인지 나눕니다. 정규식과 규칙만 쓰고 모델은 부르지 않습니다. |
| 17 기억 | `backend/app/ai/register.py` | `build_profile` 841–904 | 내 메시지 최근 500건을 시간 순서로 늘어놓고, 상대별로 말투와 호칭이 언제 바뀌었는지 구간으로 나눕니다. |
| 17 기억 | `backend/app/services/suggestion_service.py` | `suggest_persona_for_contact` 134–234 | 상대와의 대화를 분석해 설정을 제안합니다. 사용자가 반영 버튼을 누르기 전까지는 아무것도 저장하지 않습니다. |
| 17 기억 | `backend/app/ai/register_suggest.py` | `build_card` 148–187 | "이 상대에게 쓰는 말투가 바뀌었어요" 같은 제안 카드를 만들고, 근거가 된 원문 메시지를 함께 붙입니다. |

## 19~20쪽 하네스 ② 맥락

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 19 맥락 | `backend/app/ai/prompt.py` | `build_prompt` 172–211 | 조건에 따라 보여 줄 내용을 프롬프트로 조립합니다. B는 상대 설정, C는 내가 그 상대에게 실제로 쓴 표현, D는 여기에 그래프 사실을 더합니다. 그래프 사실은 본문에 넣지 않고 주의 문구로만 씁니다. |
| 19 맥락 | `backend/app/ai/prompt.py` | `fit_examples` 139–157 | 예시가 너무 길어지지 않게 하나 600자, 문체 예시 합계 2,400자, 사실 맥락 합계 1,200자로 자릅니다. 상한에 걸리지 않으면 예전과 글자까지 같은 프롬프트가 나와 평가 결과를 비교할 수 있습니다. |
| 19 맥락 | `backend/app/ai/voice.py` | `render_voice_block` 107–187 | 19쪽의 "말투 지문"입니다. 사용자가 쓴 메시지에서 자주 쓰는 어미, 문장 길이, 이모티콘 습관을 세어 프롬프트에 넣습니다. 모델은 부르지 않습니다. |
| 20 검색 상세 · C | `backend/app/ai/retrieval/vector.py` | `VectorStyleRetriever.retrieve` 73–103 | 조건 C의 벡터 검색입니다. "상황 + 초안"을 질의로 임베딩해, 같은 상대에게 첨삭 시점 이전에 보낸 내 발화 묶음을 pgvector에서 상위 4개까지 찾습니다. |
| 20 검색 상세 · C | `backend/app/ai/retrieval/vector.py` | `VectorStyleRetriever._gated_hits` 105–127 | 찾은 예시를 지금 말투 구간 안의 것으로 좁히는 부분입니다. 예를 들어 반말로 바뀐 뒤에는 존댓말 시절 예시를 보여 주지 않습니다. `STYLE_EXAMPLE_GATING` 설정을 켰을 때만 돌고, 좁힌 결과가 너무 적거나 도중에 실패하면 좁히지 않은 검색으로 돌아갑니다. |
| 20 검색 상세 · D | `backend/app/graph/retriever.py` | `GraphContextRetriever.retrieve` 104–181 | 조건 D의 그래프 검색입니다. 상대 노드를 중심으로 BM25와 임베딩으로 찾은 뒤, 첨삭 시점 이후에 생긴 사실, 이미 무효가 된 사실, 같은 출처에서 나온 중복을 뺍니다. |
| 20 검색 상세 · D | `backend/app/graph/retriever.py` | `GraphContextRetriever._rerank` 260–286 | 남은 사실을 유사도, 최근성, 사건 종류와 중요도를 섞은 점수로 다시 줄 세웁니다. |
| 20 검색 상세 · D | `backend/app/ai/retrieval/composite.py` | `CompositeRetriever.retrieve` 27–54 | D = C + 그래프 검색을 실제로 합치는 곳입니다. 그래프에 장애가 나면 C의 결과만으로 이어 가서, 사용자에게는 C 수준의 첨삭이 나갑니다. |

## 21쪽 하네스 ⑤ 개인정보와 운영

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 21 개인정보 | `backend/app/importers/pii.py` | `mask_pii` 174–182 | 저장 전에 전화번호, 계좌 같은 번호를 가립니다(18쪽 ②와 같은 함수입니다). |
| 21 개인정보 | `backend/app/api/routes/data.py` | `export_my_data` 150–225 | 사용자가 자기 데이터(상대, 설정, 대화, 첨삭 이력)를 JSON 파일 하나로 내려받습니다. |
| 21 개인정보 | `backend/app/services/deletion_service.py` | `DeletionService.delete_account` 94–106 | 계정을 지웁니다. 비밀번호를 다시 확인한 뒤 그래프 데이터를 먼저 지우고, 그다음 DB를 지웁니다. |
| 21 운영가드 | `backend/app/core/guard.py` | `inspect_production_settings` 147–253 | 운영 모드에서 위험한 설정이 있으면 서버가 아예 시작하지 않게 합니다. 외부 추적이 켜져 있거나, 사용량 한도가 없거나, 개발용 인증이 켜져 있는 경우가 여기에 걸립니다. |
| 21 사용량과 보안 | `backend/app/repositories/usage.py` | `PostgresUsageRepo.reserve_rewrite` 125–148 | 모델을 부르기 전에 그날 사용량을 먼저 예약합니다. 한도를 넘으면 모델을 부르지 않고 429로 돌려드립니다. |
| 21 사용량과 보안 | `backend/app/api/deps.py` | `require_csrf` 306–314 | 세션 쿠키로 들어온 쓰기 요청에는 `X-CSRF-Token`이 맞아야만 통과시킵니다. |
| 21 사용량과 보안 | `backend/app/core/ratelimit.py` | `RateLimiter` 121–164 | IP별로 짧은 시간 안에 너무 많은 요청이 오면 막는 요청 제한입니다. |
| 21 배포 | `scripts/ops/deploy.sh` | — | 운영 배포 스크립트입니다. 백업, 이미지 빌드, 기동, 스모크 검사를 순서대로 하고, 문제가 있으면 `rollback.sh`로 되돌립니다. |

## 22~25쪽 하네스 ④ 안전장치와 판정 모델

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 22 안전장치 · 겹 1 | `backend/app/ai/preserve.py` | `extract_preserved_items` 295–378 | 원문에서 날짜, 수량, 사람, 가능 여부, 약속, 조건, 부정 일곱 가지를 규칙으로 뽑습니다. |
| 22 안전장치 · 겹 1 | `backend/app/ai/validation.py` | `validate_output` 20–104 | 첫 번째 겹인 규칙 검증입니다. 뽑아 둔 항목이 고친 문장에도 그대로 있는지 대조하고, "10/14"와 "10월 14일"처럼 표기만 다른 것은 같은 것으로 봅니다. |
| 22 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._validate` 377–464 | 규칙 검증, 판정 모델, 말투·호칭 점검을 차례로 돌리고, 결과에 따라 추천할지, 다시 쓸지, 원문을 유지할지 정합니다. |
| 22 안전장치 · 겹 2 | `backend/app/ai/workflow.py` | `RewriteWorkflow._judge_flags` 571–588 | 두 번째 겹입니다. 규칙을 통과한 문장만 판정 모델에 넣습니다. 판정 모델에 문제가 생겨도 요청은 실패하지 않고 규칙 결과로 이어 갑니다. |
| 22 안전장치 · 겹 2 | `backend/app/ai/judge.py` | `TransformersJudge.assess` 143–151 | 사실 변경, 부정 뒤집힘, 약속 변경, 사실 추가 네 라벨의 점수를 내고 문턱을 넘은 라벨을 표시합니다. 설정이 warn이면 경고만, enforce이면 다시 쓰기로 이어집니다. |
| 22 안전장치 · 겹 3 | `backend/app/ai/workflow.py` | `RewriteWorkflow._fallback` 536–567 | 세 번째 겹입니다. 다시 써도 통과하지 못하면 원문을 그대로 돌려드리고, 걸린 내용은 경고로 보여 드립니다. 말투 점수가 높다고 사실 보존 실패를 덮지 않습니다. |
| 23 규칙의 한계 | `ml/step0/make_sheet.py` | `main` 219–247 | 규칙을 통과한 실제 첨삭 결과에서 사람이 다시 읽을 쌍을 모으는 스크립트입니다. 어느 조건에서 나온 결과인지는 가려 둡니다. |
| 23 규칙의 한계 | `ml/step0/tally.py` | `tally` 226–343 | 다시 읽은 결과를 모아 셉니다. 23쪽의 "205쌍 중 21쌍(약 10%)은 뜻이 달라져 있었다"는 숫자가 여기서 나왔습니다. |
| 24 판정 모델 · 1 중간 과제 | `ml/train_intermediate.py` | `main` 1130–1197 | A.X-Encoder-base에 KorNLI, KLUE-NLI를 먼저 학습시켜 두 문장의 뜻이 같은지 보는 힘을 익히게 합니다. |
| 24 판정 모델 · 2 합성 쌍 | `ml/data/generate/cli.py` | `main` 347–483 | Claude로 학습용 합성 쌍을 만듭니다. 초안 하나마다 정상 1~2쌍과 위반 3~4쌍을 만들고, 비용 승인 없이는 실행되지 않게 해 두었습니다. |
| 24 판정 모델 · 3 미세조정 | `ml/train.py` | `run_seed` 319–510 | 네 라벨 다중 분류로 전체 미세조정을 합니다. 시드 다섯 개로 한 번씩 학습했고, 서비스에는 시드 46을 씁니다. |
| 24 판정 모델 · 문턱 | `ml/evaluate.py` | `threshold_at_fpr` 52–64 | 검증 데이터의 정상 쌍에서 오탐이 1%가 되는 점수를 찾아 라벨별 문턱으로 정합니다. |
| 24 판정 모델 · 내보내기 | `ml/export_judge.py` | `main` 51–96 | 학습한 모델을 문턱과 함께 서비스가 바로 읽는 폴더(`judge.json` 포함)로 내보냅니다. 이 폴더를 `JUDGE_MODEL_DIR`에 적으면 서버가 불러옵니다. |
| 24 판정 모델 · 비교 실험 | `ml/run_experiments.py` | `main` 142–214 | 모델, 학습 방법(LoRA·head·전체), 손실, 데이터 양을 바꾼 비교 실험 24개를 차례로 돌립니다. 학습, 평가, 실제 출력 채점까지 한 번에 합니다. |
| 24 판정 모델 · 재현 | `ml/colab/train_judge_a100.ipynb` | — | 코랩 A100에서 중간 과제부터 본 학습, 평가, 내보내기까지 처음부터 다시 돌리는 노트북입니다. 약 53분 걸렸습니다. |
| 25 판정 모델 검증 | `ml/evaluate.py` | `detection` 159–194 | 합성 시험 데이터에서 문턱을 넘긴 위반 쌍을 세어 재현율과 오탐률을 냅니다. 25쪽의 합성 시험 99%가 여기서 나왔습니다. |
| 25 판정 모델 검증 | `ml/score_pairs.py` | `against_labels` 100–124 | 실제 첨삭 출력을 판정 모델로 채점해 정답과 견줍니다. 25쪽의 실제 출력 60%와 v3~v7 오탐률이 여기서 나왔습니다. |
| 25 판정 모델 검증 · v3 | `ml/augment_address.py` | `augment` 78–110 | 호칭 보강입니다. 고친 문장 앞에 이름과 호칭을 붙인 정상 쌍을 더해서 "호칭이 붙으면 위반"이라는 지름길을 막았습니다. |
| 25 판정 모델 검증 · v4·v5 | `ml/augment_politeness.py` | `augment` 284–390 | 맺음 인사와 강조 표현을 붙인 정상 쌍, 그리고 없던 사정을 덧붙인 위반 쌍을 같이 만듭니다. 정상과 위반 양쪽에 똑같이 붙여야 지름길이 생기지 않습니다. |
| 25 판정 모델 검증 · v7 | `ml/augment_politeness.py` | `delay_in_original` 172–175 | v7에서 더한 부분입니다. 원문에 "늦"이라는 글자가 없어도 늦는다는 뜻이 있는지를 보고 정상과 위반을 나눕니다. |
| 25 하네스 쪽 개선 | `backend/app/ai/judge.py` | `strip_address` 80–90 | 판정하기 전에 상대 설정이 넣어 준 호칭을 떼어 냅니다. 설정대로 붙인 호칭 때문에 위반으로 걸리는 일을 막습니다. |
| 25 하네스 쪽 개선 | `backend/app/ai/judge.py` | `TransformersJudge._culprit` 153–168 | 위반이 나오면 문장을 하나씩 빼 보며 어느 문장이 문제인지 짚고, 다시 쓸 때 그 문장을 프롬프트에 알려 줍니다. |

## 27~30쪽 성능지표와 평가

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 27 평가 방법 | `evals/run_eval.py` | `run` 432–454 | 생성 모델, 프롬프트, 규칙 버전, 사고 깊이를 고정해 두고 조건(A~D)이나 판정 방식만 바꿔 가며 같은 사례를 돌립니다. |
| 27 평가 방법 | `evals/run_eval.py` | `_run_with_state` 457–646 | 결과 한 줄마다 사용한 모델, 프롬프트, 검증 규칙 버전을 함께 적어서 다른 실행의 결과와 섞이지 않게 합니다. |
| 27 평가 방법 | `evals/report.py` | `main` 1490–1544 | 결과 CSV로 비교 보고서의 숫자와 표를 자동으로 채웁니다. 해석과 결론은 사람이 쓰는 자리로 따로 남겨 둡니다. |
| 27 모델도 바꿔서 확인 | `ml/data/generate/external.py` | `import_` 259–363 | 다른 회사 모델(GPT, Gemini)이 만든 시험 문장을 평가용 쌍으로 바꿉니다. 계획과 다른 정답을 낸 쌍은 뺍니다. |
| 28 목표 대비 결과 | `evals/summarize.py` | `summarize_rows` 197–256 | 조건별로 규칙 검증 통과율, 응답 시간 p50·p95, 토큰, 비용 어림, 검색 Recall@5를 모읍니다. 28쪽 표의 숫자가 여기서 나왔습니다. |
| 28 목표 대비 결과 | `evals/run_eval.py` | `judge_signals` 354–373 | 판정 모델을 켰을 때와 껐을 때를 비교하려고 판정 결과를 따로 적습니다. 28쪽의 "240회 중 11회 → 2회"가 이 값입니다. |
| 28 사용자 격리 | `backend/tests/test_api.py` | `test_user_isolation` 114–121 | 사용자 B가 사용자 A의 상대를 조회하거나, 그 상대로 첨삭을 요청하거나, A의 첨삭 결과를 읽으려 하면 모두 막히는지 확인하는 테스트입니다. 저장소 단위의 교차 검사는 `test_repos_postgres.py`에도 있습니다. |
| 28 목표 대비 결과 | `evals/results/2026-11-27-v5-voice-dev16-repeat3.md` | — | 평가 사례 16개를 조건 4가지로 3번씩 돌린 결과 기록입니다. |
| 28 목표 대비 결과 | `evals/results/2026-12-01-judge-on-off.md` | — | 판정 모델을 켠 경우와 끈 경우를 각각 240번씩 돌린 결과 기록입니다. |
| 29 사람 블라인드 평가 | `scripts/make_blind_sheet.py` | `main` 148–247 | 평가자에게 나눠 줄 시트를 만듭니다. 조건 이름을 가리고 평가자마다 순서를 다르게 섞어서, 어느 조건의 결과인지 모른 채 채점하게 했습니다. 정답 키는 따로 두고 저장소에는 올리지 않습니다. |
| 29 사람 블라인드 평가 | `evals/style_rubric.md` | — | 말투 점수(5점 만점)를 매기는 기준과 평가 진행 순서를 적은 루브릭입니다. |
| 29 가장 약했던 사례 | `backend/app/ai/workflow.py` | `_register_mismatch` 201–217 | "서연아" + 존댓말이 섞였던 사례를 고친 사후 점검입니다. 출력의 반말·존댓말이 설정과 다르면 짚어 냅니다. 프롬프트 v6의 규칙과 함께 넣은 뒤 24회 중 11회였던 섞임이 0회가 되었습니다. |
| 29 가장 약했던 사례 | `evals/results/2026-12-07-v6-voice-dongi.md` | — | 위 사례를 프롬프트 v6와 사후 점검을 넣은 뒤 다시 돌린 결과 기록입니다. |
| 30 테스트와 실행 | `scripts/demo_check.py` | `main` 1019–1050 | 시연 흐름 회귀 검사입니다. 가입부터 계정 삭제까지 30단계를 모델 호출 없이 몇 초 안에 확인합니다. |
| 30 테스트와 실행 | `backend/tests/test_demo_flow.py` | `test_demo_flow_runs_every_scene_with_the_graph_off` 116–139 | 같은 시연 흐름 검사를 서버 없이 pytest로 돌리는 테스트입니다. |
| 30 테스트와 실행 | `.github/workflows/ci.yml` | — | 커밋마다 GitHub Actions에서 lint, 단위·통합 테스트, Postgres 통합 테스트, 운영 구성 스모크를 돌리는 설정입니다. |
| 30 테스트와 실행 | `docs/guides/reviewer-guide.md` | — | 심사위원용 실행 안내입니다. Docker 명령 세 개로 띄울 수 있고, API 키가 없어도 가짜 모델로 전체 흐름을 확인하실 수 있습니다. |

## 31쪽 기획안에서 달라진 점

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 31 기획안 대비 | `docs/guides/idea-to-implementation.md` | — | 아이디어 경진대회 기획안과 지금 구현을 항목별로 견준 문서입니다. 멀티 에이전트가 단일 에이전트로, Messenger API가 내보낸 대화 가져오기로, LLMGraphTransformer가 Graphiti로 바뀐 까닭을 적었습니다. |
| 31 기획안 대비 | `backend/app/core/config.py` | `Settings` 18–247 | 판정 모델(`JUDGE_MODE`), 말투 점검, 그래프 같은 새로 더한 기능은 모두 설정값으로 켜고 끕니다. 판정 모델은 기본으로 꺼져 있고, 운영 서버에서는 warn으로 켜 두었습니다. |
| 31 기획안 대비 | `backend/app/ai/judge.py` | `TransformersJudge.scores` 134–141 | 남은 한계도 코드에 그대로 적어 두었습니다. 256토큰보다 긴 글은 학습 때 본 적 없는 길이라서 판정하지 않고 넘어갑니다. |
