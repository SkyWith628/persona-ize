# 코드 정리 페이지

발표 자료의 각 장이 말하는 기능이 코드 어디에서 실행되는지 적은 표입니다. 심사위원이 제출 코드에서 바로
찾아갈 수 있게 하는 것이 목적이며, 대회 양식(발표 페이지 · 파일명 · 실행 부분 라인 · 코드 설명)을 따릅니다.

- **발표 페이지**: 최종 발표 자료(22쪽)의 쪽 번호와 그 장의 제목입니다. 1·2쪽(표지·문제), 15쪽(한계 고백),
  20쪽(기대효과), 21쪽(감사 인사)은 코드가 없는 장이라 표에 없습니다. 22쪽(예상 질문)의 답은 각 장의 줄로 갑니다.
- **실행 부분 라인**: 함수·클래스 이름과 그 정의가 차지하는 줄(첫 줄–끝 줄, 데코레이터 포함)입니다. 코드를 고쳐
  줄이 밀리면 `python3 scripts/code_map.py --fix`가 이름을 따라 다시 적고, 검사(`python3 scripts/code_map.py`)는
  pytest에서도 돕니다. 줄 번호 없이 이름만 적은 칸은 파이썬이 아닌 파일(Swift·JS), `—`는 폴더·프롬프트·문서처럼
  줄을 짚지 않는 칸입니다.
- 경로는 저장소 맨 위 기준입니다. 실행 방법은 [심사위원용 실행 안내](reviewer-guide.md)에 있습니다.

## 한눈에 — 첨삭 한 번이 지나는 길

화면(`compose.js`) → API(`create_rewrite`) → 서비스(`RewriteService._rewrite`, 조건 자동 선택·사용량 예약) →
워크플로(`RewriteWorkflow`: 분석 → 검색 → 프롬프트 조립 → 생성 → 규칙 검증 → 판정 모델 → 추천 또는 재생성 1회 →
원문 유지) → 이력 저장. 아래 표는 이 길을 발표 순서대로 나눈 것입니다.

## 3쪽 · 무엇을 만들었나

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 3 무엇을 만들었나 | `backend/app/web/js/views/compose.js` | — | PC·모바일 웹의 첨삭 화면. 상대를 고르고 초안을 넣으면 첨삭 API를 부르고, 추천·지킨 항목·주의를 보여 준다(자동 전송 없음) |
| 3 무엇을 만들었나 | `backend/app/api/routes/rewrites.py` | `create_rewrite` 87–96 | 첨삭 요청 API(`POST /v1/rewrites`). 로그인한 사용자로만 받고 본문의 user_id는 믿지 않는다 |
| 3 무엇을 만들었나 | `apps/ios/Keyboard/KeyboardController.swift` | `KeyboardController` | 아이폰 보조 키보드. 입력창의 글을 읽어 첨삭을 받고, 사용자가 고른 결과만 입력창에 넣는다 |
| 3 무엇을 만들었나 | `docker-compose.prod.yml` | — | 운영 구성. Caddy(HTTPS)만 밖으로 열고 FastAPI·PostgreSQL(pgvector)·Neo4j·백업은 내부 네트워크 |

## 4~6쪽 · 에이전트 해부도 — 모델 넷, 하네스 여섯

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 5 모델 넷 | `backend/app/ai/providers/anthropic_provider.py` | `AnthropicProvider.generate` 37–78 | 생성 모델(Claude Opus 5.5) 호출. 구조화 출력으로 고친 문장·지킨 항목을 받는다 |
| 5 모델 넷 | `backend/app/ai/judge.py` | `TransformersJudge` 109–168 | 판정 모델(직접 학습한 judge-v7). 서버 CPU에서 원문·고친 문장 쌍을 판정하고, 밖으로 아무것도 보내지 않는다 |
| 5 모델 넷 | `backend/app/graph/client.py` | `GraphAnthropicClient` 48–51 | 기억 정리 모델(Claude Haiku 4.5)을 Graphiti에 붙이는 어댑터. Graphiti가 넘기는 지원 안 되는 인자를 떼어 낸다 |
| 5 모델 넷 | `backend/app/ai/embeddings.py` | `LocalE5Embedder` 30–65 | 기억 찾기 임베딩(e5-small). 서버 안에서 `query:`/`passage:` 접두를 붙여 벡터로 바꾼다 |
| 6 하네스 여섯 | `backend/app/core/guard.py` | `inspect_production_settings` 157–263 | 하네스 ⑤ 개인정보·운영: 운영 모드에서 추적(LangSmith)이 켜져 있거나 사용량 한도가 없으면 서버 시작을 거부한다 |
| 6 하네스 여섯 | `backend/app/repositories/usage.py` | `PostgresUsageRepo.reserve_rewrite` 125–148 | 하네스 ⑤: 모델을 부르기 전에 사용자·하루 요청 수를 원자적으로 예약한다(넘으면 429) |

## 7쪽 · 하네스 ① 흐름 — 다음 단계는 코드가 정한다

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 7 하네스 ① 흐름 | `backend/app/services/rewrite_service.py` | `RewriteService._rewrite` 353–432 | 소유권 확인 → 조건 결정 → 사용량 예약 → 검색기 고르기 → 워크플로 실행 → 이력 저장 |
| 7 하네스 ① 흐름 | `backend/app/services/rewrite_service.py` | `RewriteService.resolve_auto` 206–220 | 조건 A~D 자동 선택. 설정·쌓인 대화·그래프 기억이 있는지를 보고 하네스가 고른다 |
| 7 하네스 ① 흐름 | `backend/app/ai/workflow.py` | `RewriteWorkflow._build_graph` 241–259 | LangGraph 상태 그래프: 분석 → 검색 → 프롬프트 조립 → 생성 → 검증 → 추천/원문 유지 |
| 7 하네스 ① 흐름 | `backend/app/ai/workflow.py` | `_after_validate` 172–184 | 검증 뒤 갈림길. 통과면 추천, 실패면 실패 이유를 붙여 한 번만 다시 쓰고, 그래도 실패면 원문 유지 |
| 7 하네스 ① 흐름 | `backend/app/ai/workflow.py` | `RewriteWorkflow.run` 261–271 | 그래프 실행 진입점. 추적·체크포인터 없이 돈다(원문이 밖으로 나가거나 저장되지 않게) |

## 8쪽 · 하네스 ② 맥락 — 조건 A/B/C/D

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 8 하네스 ② 맥락 | `backend/app/prompts/rewrite-v5` | — | 프롬프트 본문(코드가 아니라 md). 버전마다 폴더를 두어 평가에서 옛 버전을 재현한다 |
| 8 하네스 ② 맥락 | `backend/app/ai/prompt.py` | `build_prompt` 172–211 | 상대 설정(B)·과거 표현(C)·그래프 사실(D)을 프롬프트로 조립한다. 그래프 사실은 본문이 아니라 주의용 |
| 8 하네스 ② 맥락 | `backend/app/ai/prompt.py` | `fit_examples` 139–157 | 예시 글자 수 상한. 상한에 안 걸리면 프롬프트가 예전과 글자까지 같다(평가 재현성) |
| 8 하네스 ② 맥락 | `backend/app/ai/voice.py` | `render_voice_block` 116–196 | 말투 지문: 내 메시지에서 어미·문장 길이·이모티콘 버릇을 세어 프롬프트에 넣는다(모델 호출 없음) |
| 8 하네스 ② 맥락 | `backend/app/ai/retrieval/vector.py` | `VectorStyleRetriever.retrieve` 73–103 | C: 같은 상대에게 내가 실제로 쓴 발화 묶음을 벡터 검색(pgvector, e5) |
| 8 하네스 ② 맥락 | `backend/app/graph/retriever.py` | `GraphContextRetriever.retrieve` 126–203 | D: 지식 그래프에서 상대와 이어진 사건을 찾고 시점·무효화·중복을 걸러 재정렬한다 |
| 8 하네스 ② 맥락 | `backend/app/ai/retrieval/composite.py` | `CompositeRetriever.retrieve` 27–54 | D = C의 과거 표현 + 그래프의 사실 맥락 |

## 9쪽 · 하네스 ③ 기억 — 내 말투를 데이터에서

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 9 하네스 ③ 기억 | `backend/app/importers/kakao.py` | `parse_kakao` 211–214 | 카카오톡 내보내기(.txt 세 변형·PC .csv) 읽기 |
| 9 하네스 ③ 기억 | `backend/app/importers/telegram.py` | `parse_telegram` 92–130 | 텔레그램 `result.json` 읽기 |
| 9 하네스 ③ 기억 | `backend/app/importers/pii.py` | `mask_pii` 174–182 | 전화번호·계좌 같은 개인정보를 저장 전에 가린다 |
| 9 하네스 ③ 기억 | `backend/app/services/import_service.py` | `ImportService.import_parsed` 304–381 | 화자 지정 → 중복 제거 → 저장. 묶음 생성·임베딩·그래프 수집은 뒤에서 돈다 |
| 9 하네스 ③ 기억 | `backend/app/ai/episodes.py` | `build_episodes` 42–75 | 내 연속 발화 + 앞 맥락을 검색 단위 묶음으로(C의 기억) |
| 9 하네스 ③ 기억 | `backend/app/graph/ingest.py` | `GraphIngestService.ingest_user` 266–290 | 가져온 대화를 사용자별로 시각 순으로 그래프에 넣는다(D의 기억, 사용량 상한 적용) |
| 9 하네스 ③ 기억 | `backend/app/ai/register.py` | `build_profile` 854–917 | 문장 어미(합쇼체·해요체·반말)를 분류해 상대별 말투·호칭이 언제 바뀌었는지 구간을 만든다(모델 호출 없음) |
| 9 하네스 ③ 기억 | `backend/app/services/suggestion_service.py` | `suggest_persona_for_contact` 137–237 | 상대의 대화로 말투 프로필을 만들고 그래프 단서를 더해 설정 제안을 낸다. 누르기 전에는 저장하지 않는다 |
| 9 하네스 ③ 기억 | `backend/app/ai/register_suggest.py` | `build_card` 148–187 | "이 상대에게 쓰는 말투가 바뀌었어요" 제안 카드와 근거 원문 |

## 10쪽 · 하네스 ④ 안전장치 — 세 겹

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 10 하네스 ④ 안전장치 | `backend/app/ai/preserve.py` | `extract_preserved_items` 295–378 | 원문에서 날짜·시각·수량·금액·부정·약속을 규칙으로 뽑는다 |
| 10 하네스 ④ 안전장치 | `backend/app/ai/validation.py` | `validate_output` 20–104 | 1겹 규칙 검증: 뽑은 항목이 고친 문장에 그대로 있는지 본다("10/14" = "10월 14일") |
| 10 하네스 ④ 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._validate` 370–435 | 규칙 검증과 판정 모델을 차례로 부르고 재생성·원문 유지를 정한다 |
| 10 하네스 ④ 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._judge_flags` 535–552 | 2겹: 규칙을 통과한 결과만 판정 모델에 보낸다. 판정 모델이 고장 나도 요청은 실패시키지 않는다 |
| 10 하네스 ④ 안전장치 | `backend/app/ai/judge.py` | `TransformersJudge.assess` 143–151 | 라벨 넷(사실 변경·부정 뒤집힘·약속 변경·사실 추가)의 점수가 문턱을 넘으면 건다 |
| 10 하네스 ④ 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._fallback` 500–531 | 3겹: 다시 만들어도 실패하면 원문을 그대로 돌려준다. 자동 전송은 없다 |

## 11쪽 · 모델 ② 판정 모델 — 직접 학습

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 11 판정 모델 | `ml/data/generate/cli.py` | `main` 347–483 | 합성 쌍 생성(초안 하나에 정상 1~2 + 위반 3~4). 예산 승인 없이는 돌지 않는다 |
| 11 판정 모델 | `ml/train_intermediate.py` | `main` 1130–1197 | 중간 과제 학습: 한국어 인코더에 KorNLI → KLUE-NLI로 "같은 뜻인가"를 먼저 익힌다 |
| 11 판정 모델 | `ml/train.py` | `run_seed` 319–510 | 판정 모델 미세조정(라벨 4개, 시드마다 한 번) |
| 11 판정 모델 | `ml/evaluate.py` | `threshold_at_fpr` 52–64 | 검증 묶음에서 오탐률 1%에 맞춘 문턱을 정한다 |
| 11 판정 모델 | `ml/export_judge.py` | `main` 51–96 | 학습한 모델 하나를 서비스가 읽는 폴더(`models/judge`)로 문턱과 함께 내보낸다 |
| 11 판정 모델 | `ml/colab/train_judge_a100.ipynb` | — | 코랩 A100에서 중간 과제 → 판정 모델(시드 5개) → 평가 → 내보내기를 한 번에(약 53분) |

## 12~13쪽 · 점수표 — 점점 어려운 시험지

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 12 점수표 | `ml/evaluate.py` | `detection` 159–194 | 시험지 ①(합성 시험 묶음): 문턱을 넘긴 쌍으로 재현율·오탐률을 센다 |
| 12 점수표 | `ml/evaluate.py` | `auroc` 93–98 | 위반 비율에 흔들리지 않는 숫자(AUROC). 합성 시험 묶음 기준 |
| 12 점수표 | `ml/score_pairs.py` | `summarize` 41–86 | 시험지 ②~④(실제 첨삭 출력 쌍): 시드마다 문턱을 넘긴 비율을 센다 |
| 13 그림 | `ml/data/generate/external.py` | `import_` 259–363 | 시험지 ⑤: 다른 회사 모델(GPT·Gemini 계열)이 만든 답을 계획에 맞춰 쌍으로 바꾼다. 계획과 다른 정답을 낸 쌍은 버린다 |
| 13 그림 | `ml/merge_data.py` | `main` 100–145 | 다른 모델의 쌍을 Claude 검증 묶음과 합쳐 같은 평가(`ml/evaluate.py`)에 넣는다 |

## 14쪽 · 합성 99% 대 실제 60% — 모델과 하네스를 같이 고쳤다

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 14 합성 대 실제 | `ml/step0/make_sheet.py` | `main` 219–247 | 실제 첨삭 출력에서 읽을 쌍을 모은다(조건은 가린다) |
| 14 합성 대 실제 | `ml/score_pairs.py` | `against_labels` 100–124 | 실제 출력 쌍을 판정 모델로 채점해 정답과 견준다 |
| 14 합성 대 실제 | `ml/augment_address.py` | `augment` 78–110 | 모델 쪽 고침(v3): 고친 문장에 이름이 든 호칭을 붙인 정상 쌍 |
| 14 합성 대 실제 | `ml/augment_politeness.py` | `augment` 284–390 | 모델 쪽 고침(v4·v5): 맺음 인사·강조를 붙인 정상 쌍과 사정을 덧붙인 위반 쌍을 똑같이 만든다 |
| 14 합성 대 실제 | `ml/augment_politeness.py` | `delay_in_original` 172–175 | 모델 쪽 고침(v7): 원문이 늦음을 뜻으로 말했는지 본다. "늦" 글자가 아니라 뜻으로 정상·위반을 가른다 |
| 14 합성 대 실제 | `backend/app/ai/judge.py` | `strip_address` 80–90 | 하네스 쪽 고침: 판정 전에 설정이 준 호칭을 뗀다 |
| 14 합성 대 실제 | `backend/app/ai/judge.py` | `TransformersJudge._culprit` 153–168 | 하네스 쪽 고침: 걸리면 문장을 하나씩 빼고 다시 판정해 문제 문장을 짚고, 재생성 프롬프트에 넣는다 |
| 14 합성 대 실제 | `ml/run_experiments.py` | `main` 142–214 | 비교 실험 24개를 차례로(학습 → 평가 → 실제 출력 채점) |

## 16쪽 · 하네스 ⑥ 평가 — 모델은 고정하고, 그다음 바꿔 본다

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 16 하네스 ⑥ 평가 | `evals/run_eval.py` | `run` 432–454 | 생성 모델·프롬프트를 설정으로 한 번 고정하고, 조건과 판정 모드만 바꿔 돈다 |
| 16 하네스 ⑥ 평가 | `evals/run_eval.py` | `_run_with_state` 457–646 | 결과 행마다 모델·프롬프트·검증 규칙 버전을 적어 실행끼리 섞이지 않게 한다 |
| 16 하네스 ⑥ 평가 | `docs/guides/external-model-data.md` | — | 다른 회사 모델로 시험 쌍·평가 사례를 만드는 지침서(같은 계획·같은 지침) |
| 16 하네스 ⑥ 평가 | `ml/data/generate/external.py` | `export` 130–189 | Claude에게 준 것과 같은 계획·지침으로 다른 모델에 붙여넣을 요청 파일을 만든다(모델 호출 없음) |

## 17쪽 · 시연

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 17 시연 | `scripts/demo_check.py` | `main` 1019–1050 | 시연 장면 0~5(가입 → 가져오기 → 첨삭 → 말투 제안 → 이력 → 계정 삭제)를 모델 호출 없이 끝까지 확인 |
| 17 시연 | `backend/app/api/routes/data.py` | `export_my_data` 150–225 | 장면 4: 내 데이터 내려받기(상대·설정·대화·첨삭 이력을 JSON으로) |
| 17 시연 | `backend/app/services/deletion_service.py` | `DeletionService.delete_account` 99–111 | 장면 4: 계정 삭제. 비밀번호를 다시 확인하고 그래프 → DB 순으로 지운다 |

## 18쪽 · 평가 결과

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 18 평가 결과 | `evals/run_eval.py` | `judge_signals` 354–373 | 판정 모델 켬·끔 비교: 판정 결과를 `judge_*` 열로 남긴다 |
| 18 평가 결과 | `evals/summarize.py` | `summarize_rows` 197–256 | 조건별 규칙 검증 통과율·지연 p50/p95·토큰·비용 어림·Recall 집계 |
| 18 평가 결과 | `evals/results/2026-11-27-v5-voice-dev16-repeat3.md` | — | rewrite-v5 + 말투 지문, dev 16사례 × 조건 4 × 3회 실측 기록 |
| 18 평가 결과 | `evals/results/2026-12-01-judge-on-off.md` | — | 판정 모델 켬(`enforce`)·끔(`warn`) 240회씩 실측 기록 |

## 19쪽 · 한계

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 19 한계와 다음 | `backend/app/ai/judge.py` | `TransformersJudge.scores` 134–141 | 256토큰을 넘는 긴 글은 자르지 않고 판정을 건너뛴다(학습 때 본 적 없는 길이) |
| 19 한계와 다음 | `backend/app/core/config.py` | `Settings` 18–240 | 판정 모델 기본값 `JUDGE_MODE=off`. 오탐이 더 내려가면 설정 하나로 `warn`·`enforce`로 켠다 |
