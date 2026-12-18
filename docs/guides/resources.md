# 리소스 링크 모음

Persona_ize 팀 프로젝트의 코드, 모델, 데이터, 실험 기록을 내려받을 수 있는 곳을 한곳에 모았습니다.
모든 데이터는 직접 만든 합성 자료이고, 실제 사람의 대화나 팀원 개인 평가 시트는 올리지 않았습니다.

## 바깥에 올려 둔 것

| 무엇 | 링크 | 메모 |
|---|---|---|
| 코드 저장소 (Git) | <https://github.com/SkyWith628/persona-ize> | 공개 저장소입니다. 실행 방법은 [심사위원용 실행 안내](reviewer-guide.md) |
| 의미 보존 판정 모델 (judge-v7, 시드 46) | <https://huggingface.co/skywith628/persona-ize-judge> | 공개, 로그인 없이 내려받기 가능(약 570MB). 서비스에서 켜는 법은 실행 안내 5절 |
| 판정 모델 학습 데이터·학습 기록·비교 실험 표와 그림 | [구글 드라이브 `persona-ize-ml`](https://drive.google.com/drive/folders/14PNL0pCVL8Rz1A23ZBVJ1LqXUZ7LH2zh?usp=sharing) | 링크가 있으면 누구나 보기. 코랩 노트북이 읽는 경로와 같습니다 |

## 저장소 안에 있는 것

| 무엇 | 위치 | 메모 |
|---|---|---|
| 합성 과거 대화 (가져오기·검색·그래프 실험용) | [data/synthetic/](../../data/synthetic/README.md) | 형식 설명은 폴더의 README |
| 평가 사례와 등장인물 | `evals/eval_cases.csv` · `evals/characters.csv` | 열 설명은 [dataset-guide.md](dataset-guide.md) |
| 말투 채점 기준(루브릭) | [evals/style_rubric.md](../../evals/style_rubric.md) | 사람 블라인드 평가에 쓴 기준 |
| 평가 실행 결과(CSV)와 해석 기록 | [evals/results/](../../evals/results/) | 실제 모델로 돌린 기록만 둡니다 |
| 다른 회사 모델(GPT·Gemini)로 만든 교차 검증 자료 | [external-model-data.md](external-model-data.md) · `evals/results/2026-12-04-track2-*.csv` | 만드는 법과 결과 |
| 판정 모델 학습·평가 코드와 설정 | [ml/README.md](../../ml/README.md) · `ml/configs/` | 학습 데이터 생성 설정(`datagen-*.json`)과 학습 설정(`judge-*.json`) |
| 코랩 A100 재학습 노트북 | [ml/colab/train_judge_a100.ipynb](../../ml/colab/train_judge_a100.ipynb) | 전체 약 53분(12/3 실행) |
| 발표 내용과 코드 위치 대응표 | [코드 정리 페이지](code-map.md) | 대회 양식(발표 페이지, 파일명, 실행 부분 라인, 코드 설명) |
| 아이디어 경진대회 기획안 대비 달라진 점 | [idea-to-implementation.md](idea-to-implementation.md) | |
| 설계 문서와 결정 기록 | [docs/design/project-design.md](../design/project-design.md) · [docs/project/decisions.md](../project/decisions.md) | |
| API 목록 | [api.md](api.md) | |

## 올리지 않은 것

- 실제 카카오톡 대화 파일: 개인정보라 저장소와 드라이브 어디에도 두지 않았습니다. 테스트에는 형식만 본뜬 합성 내용을 씁니다.
- 팀원이 채운 블라인드 평가 시트 원본: 이름이 들어 있어 올리지 않았고, 집계 결과만 [evals/results/2026-12-07-blind-eval.md](../../evals/results/2026-12-07-blind-eval.md)에 있습니다.
- API 키 등 비밀 값: `.env.example`에 자리만 있습니다.
