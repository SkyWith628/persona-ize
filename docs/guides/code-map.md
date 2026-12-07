# 코드 정리 페이지

발표 자료에서 설명한 기능이 실제로 코드의 어느 부분에서 실행되는지 정리한 표입니다. 대회에서 받은 양식(발표 페이지, 파일명, 실행 부분 라인, 코드 설명)에 맞춰 작성했습니다.

읽는 법은 다음과 같습니다.

- 발표 페이지는 최종 발표 자료(22쪽)의 쪽 번호입니다. 표지, 문제 정의, 한계 고백, 기대효과, 감사 인사 장은 따로 연결되는 코드가 없어서 넣지 않았습니다.
- 실행 부분 라인에는 함수나 클래스 이름과 그 정의가 시작하고 끝나는 줄을 적었습니다. 코드가 바뀌어 줄이 밀리면 `python3 scripts/code_map.py --fix`로 다시 맞출 수 있고, 같은 검사가 pytest에서도 돌아갑니다. 이름만 있고 줄 번호가 없는 칸은 Swift나 JS 파일이고, `—` 표시는 폴더나 문서라서 줄을 적지 않은 칸입니다.
- 경로는 저장소 최상위 폴더 기준입니다. 직접 실행해 보시려면 [심사위원용 실행 안내](reviewer-guide.md)를 참고해 주세요.

## 첨삭 요청 하나가 처리되는 순서

사용자가 첨삭 화면에서 요청을 보내면 API가 받아 첨삭 서비스로 넘깁니다. 서비스는 어떤 조건(A~D)으로 첨삭할지 정하고 오늘 사용량을 확인한 뒤 워크플로를 실행합니다. 워크플로는 원문 분석, 과거 기록 검색, 프롬프트 조립, 문장 생성, 검증을 차례로 거치고, 검증에 통과하면 결과를 추천합니다. 통과하지 못하면 한 번 더 써 보고, 그래도 안 되면 원문을 그대로 돌려줍니다. 아래 표는 이 과정을 발표 순서에 맞춰 나눈 것입니다.

## 3쪽 무엇을 만들었나

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 3 무엇을 만들었나 | `backend/app/web/js/views/compose.js` | — | 웹 첨삭 화면입니다. 상대를 고르고 초안을 입력하면 첨삭 API를 호출하고, 추천 문장과 지킨 항목, 주의 사항을 보여 줍니다. 메시지를 대신 보내지는 않습니다. |
| 3 무엇을 만들었나 | `backend/app/api/routes/rewrites.py` | `create_rewrite` 87–96 | 첨삭 요청을 받는 API입니다. 로그인한 사용자 정보로만 처리하고, 요청 본문에 들어 있는 사용자 id는 사용하지 않습니다. |
| 3 무엇을 만들었나 | `apps/ios/Keyboard/KeyboardController.swift` | `KeyboardController` | 아이폰 보조 키보드입니다. 입력창에 쓴 글로 첨삭을 받고, 사용자가 고른 문장만 입력창에 넣어 줍니다. |
| 3 무엇을 만들었나 | `docker-compose.prod.yml` | — | 운영 서버 구성입니다. 외부에는 Caddy(HTTPS)만 열어 두고 백엔드, PostgreSQL, Neo4j, 백업은 내부 네트워크에서만 통신합니다. |

## 4~6쪽 에이전트 구조

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 5 모델 넷 | `backend/app/ai/providers/anthropic_provider.py` | `AnthropicProvider.generate` 37–78 | 문장을 생성하는 Claude Opus 5.5를 호출합니다. 고친 문장과 지킨 항목을 정해진 형식으로 받아 옵니다. |
| 5 모델 넷 | `backend/app/ai/judge.py` | `TransformersJudge` 109–168 | 저희가 직접 학습한 판정 모델(judge-v7)을 불러와 원문과 고친 문장의 뜻이 같은지 판정합니다. 서버 CPU에서 돌아가고 외부로 데이터를 보내지 않습니다. |
| 5 모델 넷 | `backend/app/graph/client.py` | `GraphAnthropicClient` 48–51 | 대화에서 사람, 사건, 사실을 뽑아 그래프로 정리할 때 쓰는 Claude Haiku 4.5 연결 부분입니다. Graphiti가 보내는 인자 중 지원되지 않는 값을 빼고 호출합니다. |
| 5 모델 넷 | `backend/app/ai/embeddings.py` | `LocalE5Embedder` 30–65 | 과거 표현을 찾을 때 쓰는 e5-small 임베딩 모델입니다. 서버 안에서 문장을 벡터로 바꿉니다. |
| 6 하네스 여섯 | `backend/app/core/guard.py` | `inspect_production_settings` 157–263 | 운영 환경에서 위험한 설정이 있는지 검사합니다. 외부 추적 기능이 켜져 있거나 사용량 한도가 없으면 서버가 시작되지 않습니다. |
| 6 하네스 여섯 | `backend/app/repositories/usage.py` | `PostgresUsageRepo.reserve_rewrite` 125–148 | 모델을 호출하기 전에 그날 사용량을 먼저 예약합니다. 한도를 넘으면 요청을 거절합니다. |

## 7쪽 흐름: 다음 단계는 코드가 정한다

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 7 흐름 | `backend/app/services/rewrite_service.py` | `RewriteService._rewrite` 353–432 | 첨삭 서비스의 본체입니다. 상대가 본인 것인지 확인하고, 조건을 정하고, 사용량을 예약한 뒤 워크플로를 실행하고 결과를 저장합니다. |
| 7 흐름 | `backend/app/services/rewrite_service.py` | `RewriteService.resolve_auto` 206–220 | 조건 A~D를 자동으로 고릅니다. 상대 설정, 가져온 대화, 그래프 기록이 있는지를 보고 판단합니다. |
| 7 흐름 | `backend/app/ai/workflow.py` | `RewriteWorkflow._build_graph` 264–282 | LangGraph로 첨삭 단계를 연결합니다. 분석, 검색, 프롬프트 조립, 생성, 검증 순서로 진행합니다. |
| 7 흐름 | `backend/app/ai/workflow.py` | `_after_validate` 193–205 | 검증 결과에 따라 다음 단계를 정합니다. 통과하면 추천하고, 실패하면 실패 이유를 알려 주고 한 번만 다시 쓰게 하며, 그래도 실패하면 원문을 유지합니다. |
| 7 흐름 | `backend/app/ai/workflow.py` | `RewriteWorkflow.run` 284–294 | 워크플로를 실행하는 함수입니다. 원문이 외부로 나가거나 따로 저장되지 않도록 추적 기능과 체크포인터 없이 실행합니다. |

## 8쪽 맥락: 조건 A/B/C/D

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 8 맥락 | `backend/app/prompts/rewrite-v5` | — | 프롬프트 원문입니다. 코드와 분리해 버전별 폴더로 관리하고, 평가할 때 이전 버전도 그대로 다시 돌려 볼 수 있습니다. |
| 8 맥락 | `backend/app/ai/prompt.py` | `build_prompt` 172–211 | 상대 설정(B), 과거 표현(C), 그래프에서 찾은 사실(D)을 프롬프트로 조립합니다. 그래프 사실은 문장에 직접 넣지 않고 주의 사항으로만 씁니다. |
| 8 맥락 | `backend/app/ai/prompt.py` | `fit_examples` 139–157 | 예시가 너무 길어지지 않도록 글자 수를 제한합니다. 제한에 걸리지 않으면 이전과 똑같은 프롬프트가 만들어져 평가 결과를 비교할 수 있습니다. |
| 8 맥락 | `backend/app/ai/voice.py` | `render_voice_block` 116–196 | 사용자가 쓴 메시지에서 자주 쓰는 어미, 문장 길이, 이모티콘 습관을 세어 프롬프트에 넣습니다. 모델은 호출하지 않습니다. |
| 8 맥락 | `backend/app/ai/retrieval/vector.py` | `VectorStyleRetriever.retrieve` 73–103 | 조건 C입니다. 같은 상대에게 사용자가 실제로 보냈던 메시지 묶음을 벡터 검색으로 찾습니다. |
| 8 맥락 | `backend/app/graph/retriever.py` | `GraphContextRetriever.retrieve` 126–203 | 조건 D입니다. 지식 그래프에서 상대와 관련된 사건을 찾고, 시점이 맞지 않거나 이미 바뀐 정보, 중복된 정보를 걸러 순서를 정합니다. |
| 8 맥락 | `backend/app/ai/retrieval/composite.py` | `CompositeRetriever.retrieve` 27–54 | 조건 D에서 C의 과거 표현과 그래프 사실을 함께 가져옵니다. |

## 9쪽 기억: 대화에서 말투 읽기

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 9 기억 | `backend/app/importers/kakao.py` | `parse_kakao` 211–214 | 카카오톡 대화 내보내기 파일(txt, PC 버전 csv)을 읽습니다. |
| 9 기억 | `backend/app/importers/telegram.py` | `parse_telegram` 92–130 | 텔레그램 내보내기 파일(result.json)을 읽습니다. |
| 9 기억 | `backend/app/importers/pii.py` | `mask_pii` 174–182 | 전화번호, 계좌번호 같은 개인정보를 저장하기 전에 가립니다. |
| 9 기억 | `backend/app/services/import_service.py` | `ImportService.import_parsed` 304–381 | 누가 본인인지 지정하고 중복 메시지를 빼서 저장합니다. 검색용 묶음 만들기와 그래프 저장은 그 뒤에 따로 진행합니다. |
| 9 기억 | `backend/app/ai/episodes.py` | `build_episodes` 42–75 | 본인이 연달아 보낸 메시지와 바로 앞의 대화를 한 묶음으로 만들어 검색에 씁니다. |
| 9 기억 | `backend/app/graph/ingest.py` | `GraphIngestService.ingest_user` 266–290 | 가져온 대화를 시간 순서대로 지식 그래프에 넣습니다. 사용량 한도도 여기서 지킵니다. |
| 9 기억 | `backend/app/ai/register.py` | `build_profile` 860–923 | 문장 끝(합쇼체, 해요체, 반말)을 분류해서 상대별로 말투와 호칭이 언제 바뀌었는지 찾습니다. 모델 없이 규칙으로만 처리합니다. |
| 9 기억 | `backend/app/services/suggestion_service.py` | `suggest_persona_for_contact` 137–237 | 상대와의 대화를 분석해 설정을 제안합니다. 사용자가 반영 버튼을 누르기 전까지는 저장하지 않습니다. |
| 9 기억 | `backend/app/ai/register_suggest.py` | `build_card` 148–187 | "이 상대에게 쓰는 말투가 바뀌었어요" 같은 제안 카드와 근거가 된 원문을 만듭니다. |

## 10쪽 안전장치 세 단계

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 10 안전장치 | `backend/app/ai/preserve.py` | `extract_preserved_items` 295–378 | 원문에서 날짜, 시각, 수량, 금액, 부정 표현, 약속을 규칙으로 뽑습니다. |
| 10 안전장치 | `backend/app/ai/validation.py` | `validate_output` 20–104 | 첫 번째 단계입니다. 뽑아 둔 항목이 고친 문장에도 그대로 있는지 확인합니다. "10/14"와 "10월 14일"처럼 표기만 다른 것은 같은 것으로 봅니다. |
| 10 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._validate` 393–480 | 규칙 검증과 판정 모델을 차례로 실행하고, 다시 쓸지 원문을 유지할지 정합니다. |
| 10 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._judge_flags` 587–604 | 두 번째 단계입니다. 규칙 검증을 통과한 문장만 판정 모델로 보냅니다. 판정 모델에 문제가 생겨도 요청 자체는 실패하지 않게 했습니다. |
| 10 안전장치 | `backend/app/ai/judge.py` | `TransformersJudge.assess` 143–151 | 사실 변경, 부정 뒤집힘, 약속 변경, 사실 추가 네 가지 점수를 계산하고 기준을 넘는 항목을 표시합니다. |
| 10 안전장치 | `backend/app/ai/workflow.py` | `RewriteWorkflow._fallback` 552–583 | 세 번째 단계입니다. 다시 써도 검증에 실패하면 원문을 그대로 돌려줍니다. |

## 11쪽 판정 모델 학습

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 11 판정 모델 | `ml/data/generate/cli.py` | `main` 347–483 | 학습용 합성 데이터를 만듭니다. 초안 하나마다 정상 문장 1~2개와 위반 문장 3~4개를 만들고, 비용 승인 없이는 실행되지 않습니다. |
| 11 판정 모델 | `ml/train_intermediate.py` | `main` 1130–1197 | 한국어 인코더를 KorNLI, KLUE-NLI로 먼저 학습시켜 두 문장의 뜻이 같은지 판단하는 능력을 익히게 합니다. |
| 11 판정 모델 | `ml/train.py` | `run_seed` 319–510 | 판정 모델을 네 가지 라벨로 미세조정합니다. 시드마다 한 번씩 학습합니다. |
| 11 판정 모델 | `ml/evaluate.py` | `threshold_at_fpr` 52–64 | 검증 데이터에서 오탐률이 1%가 되는 지점을 찾아 판정 기준값으로 정합니다. |
| 11 판정 모델 | `ml/export_judge.py` | `main` 51–96 | 학습한 모델을 서비스에서 바로 읽을 수 있는 폴더로 기준값과 함께 내보냅니다. |
| 11 판정 모델 | `ml/colab/train_judge_a100.ipynb` | — | 코랩 A100에서 중간 학습부터 판정 모델 학습, 평가, 내보내기까지 한 번에 실행하는 노트북입니다. 약 53분 걸렸습니다. |

## 12~13쪽 판정 모델 점수표

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 12 점수표 | `ml/evaluate.py` | `detection` 159–194 | 합성 시험 데이터에서 기준값을 넘긴 쌍을 세어 재현율과 오탐률을 계산합니다. |
| 12 점수표 | `ml/evaluate.py` | `auroc` 93–98 | 위반 비율에 영향을 받지 않는 지표인 AUROC를 계산합니다. |
| 12 점수표 | `ml/score_pairs.py` | `summarize` 41–86 | 실제 첨삭 결과 쌍을 시드별로 채점해 기준값을 넘긴 비율을 셉니다. |
| 13 그림 | `ml/data/generate/external.py` | `import_` 259–363 | 다른 회사 모델(GPT, Gemini)이 만든 답을 평가용 쌍으로 바꿉니다. 계획과 다른 정답을 낸 쌍은 제외합니다. |
| 13 그림 | `ml/merge_data.py` | `main` 100–145 | 다른 모델이 만든 쌍을 기존 검증 데이터와 합쳐 같은 방식으로 평가할 수 있게 합니다. |

## 14쪽 합성 데이터와 실제 결과의 차이를 줄인 과정

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 14 합성 대 실제 | `ml/step0/make_sheet.py` | `main` 219–247 | 실제 첨삭 결과에서 사람이 직접 확인할 쌍을 모읍니다. 어떤 조건에서 나온 결과인지는 가립니다. |
| 14 합성 대 실제 | `ml/score_pairs.py` | `against_labels` 100–124 | 실제 첨삭 결과를 판정 모델로 채점하고 정답과 비교합니다. |
| 14 합성 대 실제 | `ml/augment_address.py` | `augment` 78–110 | 데이터 보강(v3)입니다. 고친 문장 앞에 이름과 호칭을 붙인 정상 쌍을 추가합니다. |
| 14 합성 대 실제 | `ml/augment_politeness.py` | `augment` 284–390 | 데이터 보강(v4, v5)입니다. 맺음 인사나 강조 표현을 붙인 정상 쌍과, 없던 사정을 덧붙인 위반 쌍을 같이 만듭니다. |
| 14 합성 대 실제 | `ml/augment_politeness.py` | `delay_in_original` 172–175 | 데이터 보강(v7)입니다. 원문에 "늦"이라는 글자가 없어도 늦는다는 뜻이 있는지 확인해서 정상과 위반을 나눕니다. |
| 14 합성 대 실제 | `backend/app/ai/judge.py` | `strip_address` 80–90 | 판정하기 전에 상대 설정에서 넣은 호칭을 떼어 냅니다. |
| 14 합성 대 실제 | `backend/app/ai/judge.py` | `TransformersJudge._culprit` 153–168 | 위반이 나오면 문장을 하나씩 빼 보면서 어느 문장이 문제인지 찾고, 다시 쓸 때 그 문장을 알려 줍니다. |
| 14 합성 대 실제 | `ml/run_experiments.py` | `main` 142–214 | 비교 실험 24개를 순서대로 실행합니다. 학습, 평가, 실제 결과 채점까지 한 번에 진행합니다. |

## 16쪽 평가 방법

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 16 평가 | `evals/run_eval.py` | `run` 432–454 | 생성 모델과 프롬프트를 고정한 상태에서 조건과 판정 방식만 바꿔 가며 평가합니다. |
| 16 평가 | `evals/run_eval.py` | `_run_with_state` 457–646 | 결과마다 사용한 모델, 프롬프트, 검증 규칙 버전을 기록해서 다른 실행 결과와 섞이지 않게 합니다. |
| 16 평가 | `docs/guides/external-model-data.md` | — | 다른 회사 모델로 평가 데이터를 만들 때 쓴 안내서입니다. Claude에게 준 것과 같은 계획과 지침을 사용했습니다. |
| 16 평가 | `ml/data/generate/external.py` | `export` 130–189 | 다른 모델에 붙여 넣을 요청 파일을 만듭니다. 이 단계에서는 모델을 호출하지 않습니다. |

## 17쪽 시연

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 17 시연 | `scripts/demo_check.py` | `main` 1019–1050 | 가입, 대화 가져오기, 첨삭, 말투 제안, 이력 확인, 계정 삭제까지 시연 순서가 끝까지 잘 되는지 모델 호출 없이 확인합니다. |
| 17 시연 | `backend/app/api/routes/data.py` | `export_my_data` 150–225 | 사용자가 자기 데이터(상대, 설정, 대화, 첨삭 이력)를 JSON 파일로 내려받습니다. |
| 17 시연 | `backend/app/services/deletion_service.py` | `DeletionService.delete_account` 99–111 | 계정을 삭제합니다. 비밀번호를 다시 확인한 뒤 그래프 데이터부터 지우고 DB를 지웁니다. |

## 18쪽 평가 결과

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 18 평가 결과 | `evals/run_eval.py` | `judge_signals` 354–373 | 판정 모델을 켰을 때와 껐을 때를 비교할 수 있도록 판정 결과를 따로 기록합니다. |
| 18 평가 결과 | `evals/summarize.py` | `summarize_rows` 197–256 | 조건별로 검증 통과율, 응답 시간, 토큰 수, 예상 비용, 검색 정확도를 모아 표로 만듭니다. |
| 18 평가 결과 | `evals/results/2026-11-27-v5-voice-dev16-repeat3.md` | — | 16개 사례를 조건 4가지로 3번씩 실행한 결과 기록입니다. |
| 18 평가 결과 | `evals/results/2026-12-01-judge-on-off.md` | — | 판정 모델을 켠 경우와 끈 경우를 각각 240번씩 실행한 결과 기록입니다. |

## 19쪽 한계

| 발표 페이지 | 파일명 | 실행 부분 라인 | 코드 설명 |
|---|---|---|---|
| 19 한계와 다음 | `backend/app/ai/judge.py` | `TransformersJudge.scores` 134–141 | 256토큰보다 긴 글은 학습 때 본 적 없는 길이라 판정하지 않고 넘어갑니다. |
| 19 한계와 다음 | `backend/app/core/config.py` | `Settings` 18–247 | 판정 모델은 기본적으로 꺼져 있습니다. 오탐을 더 줄이면 설정값 하나만 바꿔 켤 수 있습니다. |
