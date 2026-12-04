# 코드 정리 페이지 (뼈대, 2026-12-03)

발표 자료의 각 장이 말하는 것이 코드 어디에서 실행되는지 적은 표입니다. 심사위원이 제출 코드에서 바로 찾아갈 수
있게 하는 것이 목적입니다.

- **발표 페이지**: 발표 자료 초안(2026-12-03)의 장 번호와 제목입니다. 발표 자료가 확정되면 번호를 다시 맞춥니다.
- **실행 라인**: 함수·클래스 이름과 그 정의가 차지하는 줄(첫 줄–끝 줄)입니다. 코드를 고쳐 줄이 밀리면
  `python3 scripts/code_map.py --fix`가 이름을 따라 다시 적고, 검사(`python3 scripts/code_map.py`)는 pytest에서도 돕니다.
  `—`는 폴더·프롬프트·화면 파일처럼 줄을 짚지 않는 칸입니다.
- 경로는 저장소 맨 위 기준입니다. 실행 방법은 [심사위원용 실행 안내](reviewer-guide.md)에 있습니다.
- `(제출 전에 채움)`: 발표 자료가 확정되면 채우거나 지울 칸입니다.

## 첨삭 한 번이 지나는 길

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 3 무엇을 만들었나 | `backend/app/web/js/views/compose.js` | — | 첨삭 화면. 상대를 고르고 초안을 넣으면 API를 부른다 |
| 3 무엇을 만들었나 | `backend/app/api/routes/rewrites.py` | `create_rewrite` 87–96 | 첨삭 요청 API(`POST /v1/rewrites`). 인증된 사용자로만 받는다 |
| 4 고정 워크플로 | `backend/app/services/rewrite_service.py` | `RewriteService._rewrite` 353–432 | 사용량 예약 → 조건(A/B/C/D)에 맞는 검색기 고르기 → 워크플로 실행 → 이력 저장 |
| 4 고정 워크플로 | `backend/app/ai/workflow.py` | `RewriteWorkflow._build_graph` 241–259 | LangGraph 상태 그래프: 분석 → 검색 → 프롬프트 조립 → 생성 → 검증 → 추천/원문 유지 |
| 4 고정 워크플로 | `backend/app/ai/workflow.py` | `_after_validate` 172–184 | 갈림길 둘 중 하나. 다음 단계를 모델이 아니라 코드가 정한다(재생성 1회, 실패 시 원문 유지) |
| 4 고정 워크플로 | `backend/app/ai/workflow.py` | `RewriteWorkflow.run` 261–271 | 그래프 실행 진입점. 추적·체크포인터 없이 돈다(원문이 밖으로 나가지 않게) |

## 조건 A/B/C/D — 프롬프트에 무엇을 넣나

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 5 조건 A/B/C/D | `backend/app/prompts/rewrite-v5` | — | 프롬프트 본문(코드가 아니라 md). 버전마다 폴더 |
| 5 조건 A/B/C/D | `backend/app/ai/prompt.py` | `build_prompt` 172–211 | 상대 설정(B)·문체 예시(C)·사실 맥락(D)을 프롬프트로 조립한다 |
| 5 조건 A/B/C/D | `backend/app/ai/prompt.py` | `fit_examples` 139–157 | 예시 글자 수 상한. 상한에 안 걸리면 프롬프트가 예전과 글자까지 같다 |
| 5 조건 A/B/C/D | `backend/app/ai/retrieval/vector.py` | `VectorStyleRetriever.retrieve` 73–103 | C: 같은 상대에게 내가 쓴 발화 묶음을 벡터 검색(pgvector) |
| 5 조건 A/B/C/D | `backend/app/graph/retriever.py` | `GraphContextRetriever.retrieve` 126–203 | D: 지식 그래프에서 상대와 이어진 사건을 찾아 시점·무효화를 거른다 |
| 5 조건 A/B/C/D | `backend/app/ai/retrieval/composite.py` | `CompositeRetriever.retrieve` 27–54 | D = C의 문체 예시 + 그래프의 사실 맥락 |
| 5 조건 A/B/C/D | `backend/app/graph/ingest.py` | `GraphIngestService.ingest_user` 272–296 | 가져온 대화를 사용자별로 시각 순으로 그래프에 넣는다(사용량 상한 적용) |

## 내 말투를 데이터에서

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 6 말투를 데이터에서 | `backend/app/importers/kakao.py` | `parse_kakao` 211–214 | 카카오톡 내보내기(.txt 세 변형·PC .csv) 읽기 |
| 6 말투를 데이터에서 | `backend/app/importers/pii.py` | `mask_pii` 174–182 | 전화번호·계좌 같은 개인정보를 저장 전에 가린다 |
| 6 말투를 데이터에서 | `backend/app/services/import_service.py` | `ImportService.import_parsed` 304–381 | 화자 지정 → 중복 제거 → 저장. 묶음 생성·임베딩은 뒤에서 |
| 6 말투를 데이터에서 | `backend/app/ai/episodes.py` | `build_episodes` 42–75 | 내 연속 발화 + 앞 맥락을 검색 단위 묶음으로 |
| 6 말투를 데이터에서 | `backend/app/ai/register.py` | `build_profile` 854–917 | 문장 어미를 분류해 상대별 말투·호칭 구간을 만든다(모델 호출 없음) |
| 6 말투를 데이터에서 | `backend/app/ai/register_suggest.py` | `build_card` 148–187 | 말투 프로필로 상대 설정 제안 카드를 만든다 |

## 세 겹 안전장치

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 7 세 겹 안전장치 | `backend/app/ai/preserve.py` | `extract_preserved_items` 295–378 | 원문에서 날짜·시각·수량·부정·약속을 규칙으로 뽑는다 |
| 7 세 겹 안전장치 | `backend/app/ai/validation.py` | `validate_output` 20–104 | 첫째 겹: 뽑은 항목이 고친 문장에 그대로 있는지 규칙으로 본다 |
| 7 세 겹 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._validate` 370–435 | 규칙 검증과 판정 모델을 차례로 부르고 재생성·원문 유지를 정한다 |
| 7 세 겹 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._judge_flags` 535–552 | 둘째 겹: 규칙을 통과한 결과만 판정 모델에 보낸다(호칭은 떼고) |
| 7 세 겹 안전장치 | `backend/app/ai/judge.py` | `TransformersJudge.assess` 143–151 | 학습한 분류 모델로 라벨 넷(사실 변경·부정 뒤집힘·약속 변경·사실 추가)을 판정 |
| 7 세 겹 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._fallback` 500–531 | 셋째 겹: 다시 만들어도 실패하면 원문을 그대로 돌려준다. 자동 전송은 없다 |

## 판정 모델 학습

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 8 판정 모델 | `ml/data/generate/cli.py` | `main` 347–483 | 합성 쌍 생성(초안 하나에 정상 1~2 + 위반 3~4). 예산 승인 없이는 돌지 않는다 |
| 8 판정 모델 | `ml/train_intermediate.py` | `main` 1130–1197 | 중간 과제 학습: KorNLI → KLUE-NLI로 한국어 함의 판단을 먼저 익힌다 |
| 8 판정 모델 | `ml/train.py` | `run_seed` 319–510 | 판정 모델 학습(라벨 4개, 시드마다 한 번) |
| 8 판정 모델 | `ml/evaluate.py` | `threshold_at_fpr` 52–64 | 검증 묶음에서 오탐률 1%에 맞춘 문턱을 정한다 |
| 8 판정 모델 | `ml/export_judge.py` | `main` 51–96 | 학습한 모델 하나를 서비스가 읽는 폴더(`models/judge`)로 내보낸다 |
| 8 판정 모델 | `ml/colab/train_judge_a100.ipynb` | — | 코랩 A100에서 중간 과제 → 판정 모델 → 평가 → 내보내기를 한 번에 |

## 판정 모델 점수표 — 점점 어려운 시험지

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 8-1 점수표 | `ml/evaluate.py` | `detection` 159–194 | 시험지 ①(합성 시험 묶음): 문턱을 넘긴 쌍으로 재현율·오탐률을 센다 |
| 8-1 점수표 | `ml/evaluate.py` | `auroc` 93–98 | 위반 비율에 흔들리지 않는 숫자(AUROC). 합성 시험 묶음 기준 |
| 8-1 점수표 | `ml/score_pairs.py` | `summarize` 41–86 | 시험지 ②~④(실제 첨삭 출력 쌍): 시드마다 문턱을 넘긴 비율을 센다 |
| 8-1 점수표 | `ml/step0/sheets/step0_sheet_new40.csv` | — | 처음 보는 원문 40건(580쌍)의 사람 판정 시트. 채우면 사람과의 일치도를 잰다 |

## 합성 99% 대 실제 60%를 찾아 고친 과정

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 9 합성 대 실제 | `ml/step0/make_sheet.py` | `main` 219–247 | 실제 첨삭 출력에서 읽을 쌍을 모은다(조건은 가린다) |
| 9 합성 대 실제 | `ml/score_pairs.py` | `against_labels` 100–124 | 실제 출력 쌍을 판정 모델로 채점해 정답과 견준다(재현율·오탐률) |
| 9 합성 대 실제 | `ml/augment_address.py` | `augment` 78–110 | 보강 v3: 고친 문장에 이름이 든 호칭을 붙인 정상 쌍 |
| 9 합성 대 실제 | `ml/augment_politeness.py` | `augment` 284–390 | 보강 v4·v5: 맺음 인사·강조를 붙인 정상 쌍, 사정을 덧붙인 위반 쌍 |
| 9 합성 대 실제 | `ml/run_experiments.py` | `main` 142–214 | 비교 실험 24개를 차례로(학습 → 평가 → 실제 출력 채점) |

## 검증 설계 — 생성 모델은 고정하고, 데이터를 만든 모델은 바꿔 본다

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 9-2 검증 설계 | `evals/run_eval.py` | `run` 432–454 | 생성 모델·프롬프트를 설정으로 한 번 고정하고, 조건과 판정 모드만 바꿔 돈다 |
| 9-2 검증 설계 | `evals/run_eval.py` | `_run_with_state` 457–646 | 결과 행마다 모델·프롬프트·검증 규칙 버전을 적어 실행끼리 섞이지 않게 한다 |
| 9-2 검증 설계 | `docs/guides/external-model-data.md` | — | 다른 회사 모델로 시험 쌍을 만드는 지침서(트랙 1: 판정 모델 재기) |
| 9-2 검증 설계 | `ml/data/generate/external.py` | `export` 130–189 | Claude에게 준 것과 같은 계획·지침으로 다른 모델에 붙여넣을 요청 파일을 만든다(모델 호출 없음) |
| 9-2 검증 설계 | `ml/data/generate/external.py` | `import_` 259–363 | 돌아온 답을 계획에 맞춰 줄로 바꾼다. 계획과 다른 정답을 낸 쌍은 버린다 |
| 9-2 검증 설계 | `ml/merge_data.py` | `main` 100–145 | 다른 모델의 쌍을 Claude 검증 묶음과 합쳐 같은 평가(`ml/evaluate.py`)에 넣는다 |

## 평가와 시연

| 발표 페이지 | 파일명 | 실행 라인 | 설명 |
|---|---|---|---|
| 10 평가 결과 | `evals/run_eval.py` | `run` 432–454 | 같은 사례를 조건 A/B/C/D로 돌려 CSV로 남긴다(판정 모델 끔·켬 포함) |
| 10 평가 결과 | `evals/run_eval.py` | `judge_signals` 354–373 | 판정 모델 켬·끔 비교: 판정 결과를 `judge_*` 열로 남긴다 |
| 10 평가 결과 | `evals/results/2026-12-01-judge-on-off.md` | — | 판정 모델 켬(`enforce`)·끔(`warn`) 240회씩 실측 기록 |
| 10 평가 결과 | `evals/summarize.py` | `summarize_rows` 197–256 | 조건별 보존 통과율·지연·토큰·비용 어림 집계 |
| 11 시연 | `scripts/demo_check.py` | `main` 1019–1050 | 가입부터 계정 삭제까지 시연 흐름 30단계를 모델 호출 없이 확인 |
