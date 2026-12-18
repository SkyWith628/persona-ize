# Persona_ize

[![CI](https://github.com/SkyWith628/persona-ize/actions/workflows/ci.yml/badge.svg)](https://github.com/SkyWith628/persona-ize/actions/workflows/ci.yml)

받는 사람에 맞게 메시지 말투를 바꿔 주되, 날짜·약속·의도는 바꾸지 않는 AI 첨삭 서비스입니다.

![첨삭 화면](docs/images/demo-compose.png)

## Overview

같은 말이라도 팀장님께 보낼 때와 친구에게 보낼 때는 다르게 써야 합니다. 그런데 AI에게 다듬어 달라고 하면 "내일 오전까지"가 "최대한 빨리"로 바뀌는 일이 생깁니다. Persona_ize는 다시 쓴 문장이 원문의 사실을 지켰는지 코드로 검사하고, 통과한 결과만 보여 줍니다. 보내는 건 항상 사용자가 직접 합니다.

| | |
| --- | --- |
| 기간 | 2026.11 ~ 2026.12 |
| 팀 | 4인, 팀장 (개발 전담) |
| 목적 | 고려대학교 지능정보 아카데미 8기 최종 프로젝트 (2026-12-21 경진대회 출품) |

## Features

- **상대별 말투**: 상대마다 존댓말 정도, 호칭, 쓰지 않을 표현을 정해 두면 그에 맞춰 다시 씁니다.
- **사실 보존 검사**: 원문의 날짜, 숫자, 약속이 결과에 남아 있는지 규칙으로 확인합니다. 실패하면 한 번 다시 쓰고, 그래도 안 되면 원문을 그대로 돌려줍니다.
- **의미 보존 판정 모델**: 규칙을 통과한 결과를 직접 학습한 한국어 분류 모델이 한 번 더 봅니다. 사실이 바뀌었는지, 부정이 뒤집혔는지, 약속이 달라졌는지, 없던 사실이 생겼는지를 가립니다. 기본은 꺼져 있고 경고만 붙이거나(`warn`) 다시 쓰게(`enforce`) 할 수 있습니다.
- **대화 가져오기**: 카카오톡·텔레그램 대화를 올리면 개인정보 패턴을 가리고, 내가 쓰던 말투를 읽어 설정 값을 제안합니다. 이 제안에는 모델을 쓰지 않습니다.
- **여러 화면**: PC 웹, 모바일 웹, 운영 대시보드, 아이폰 앱(SwiftUI)

## Tech Stack

| 영역 | 사용 기술 |
| --- | --- |
| Backend | Python, FastAPI, LangGraph, Claude API |
| ML | PyTorch, Hugging Face Transformers (A.X-Encoder 미세조정: KorNLI·KLUE-NLI → 판정 과제) |
| Data | PostgreSQL + pgvector, Neo4j (Graphiti) |
| Frontend | 빌드 없는 ES 모듈 웹 앱, SwiftUI |
| Infra | Docker Compose, Caddy (HTTPS), GitHub Actions |

## Getting Started

Docker만 있으면 API 키 없이 가짜 모델로 전체를 띄울 수 있습니다. 순서와 확인 방법은 [실행 안내](docs/guides/reviewer-guide.md)에 있습니다.

```bash
cp .env.example .env
docker compose up -d --build        # 첫 빌드 4~6분, DB 마이그레이션까지 자동
```

Docker 없이 파이썬만으로 볼 때는 DB 대신 메모리 저장소를 씁니다.

```bash
cp .env.example .env
# .env에서 DATABASE_URL, NEO4J_URI 값을 비우고 EMBEDDING_PROVIDER=fake 로 바꿉니다
python -m venv .venv && .venv/bin/pip install -e "backend[dev]"    # Windows는 .venv\Scripts\pip
cd backend && ../.venv/bin/uvicorn app.main:app --env-file ../.env
```

http://localhost:8000 에서 화면을, `/docs`에서 API를 볼 수 있습니다. DB 연결, 실제 모델, 배포는 [개발·운영 안내](docs/guides/dev.md)를 참고하세요.

## Architecture

```mermaid
flowchart LR
    A[상대 선택 + 초안] --> B[보존 항목 추출<br/>날짜·금액·약속·의도]
    B --> C[맥락 검색<br/>말투 설정 / 과거 표현 / 대화 그래프]
    C --> D[Claude로 다시 쓰기]
    D --> E{규칙 검사}
    E -- 통과 --> F[추천 표시]
    E -- 실패 --> G[1회 재생성]
    G --> E2{규칙 검사}
    E2 -- 통과 --> F
    E2 -- 실패 --> H[원문 유지]
```

요청은 Caddy와 FastAPI를 거쳐 LangGraph 워크플로로 들어가고, 모델은 다시 쓰는 단계에서만 부릅니다. 전체 구성도는 [docs/images/architecture-stack-ko.png](docs/images/architecture-stack-ko.png)에 있습니다.

## Design Decisions

**1. 사실 검사는 모델이 아니라 규칙으로 했습니다.**
다른 LLM에게 "뜻이 바뀌었나" 판정을 맡기는 방법도 있었지만, 판정 자체가 틀릴 수 있고 호출 비용이 두 배가 됩니다. 날짜·숫자·약속처럼 문자열로 확인할 수 있는 것은 규칙으로 검사했습니다. 규칙이 놓치는 미묘한 의미 변화("보내드릴게요"가 "알겠습니다"로 바뀌는 경우)는 직접 학습한 작은 판정 모델이 잡습니다. CPU에서 문장 쌍 하나에 50ms 안팎이라 서버 안에서 돌립니다. 설계는 [판정 모델 설계](docs/design/ml-judge-design-2026-11-25.md), 학습과 평가는 [ml/README.md](ml/README.md)에 있습니다.

**2. 실패하면 원문을 돌려줍니다.**
재시도를 여러 번 하면 결국 통과하는 결과가 나오긴 하지만, 응답이 느려지고 비용이 늘어납니다. 재생성은 한 번으로 제한하고, 그래도 실패하면 원문을 그대로 둡니다. 틀린 추천보다 추천이 없는 쪽이 사용자에게 덜 위험하다고 판단했습니다.

**3. 맥락을 얼마나 넣을지는 실험으로 정했습니다.**
대화 그래프(Neo4j)까지 넣는 게 가장 좋을 거라 예상했지만, 측정해 보니 토큰은 1.62배 쓰는데 나아진 사례는 적었습니다(그래프가 필요하다고 본 5개 사례 중 D가 C보다 나았던 건 1개). 아래 Evaluation 결과를 보고 기본 조건을 정했습니다.

## Evaluation

16개 사례를 네 조건으로 3번씩, 총 192회 돌렸습니다(Claude Opus 5.5, 서비스와 같은 프롬프트 `rewrite-v5`).

| 조건 | 추가 맥락 | 추천 / 원문 유지 | 지연 중앙값 |
| --- | --- | --- | --- |
| A | 없음 | 48 / 0 | 6.2초 |
| B | 상대별 말투 설정 | 48 / 0 | 3.7초 |
| C | 내가 예전에 쓴 표현 (pgvector) | 48 / 0 | 7.4초 |
| D | 대화 맥락 그래프 (Neo4j) | 48 / 0 | 8.9초 |

- 192회 모두 규칙 검사를 통과했고, 다시 쓴 것은 1회였습니다. 지연 p95는 네 조건 모두 목표(8초)를 넘었습니다.
- 사례를 60개로 늘려 560회를 돌린 결과도 네 조건 모두 추천 100%였습니다([기록](evals/results/2026-12-03-cases60-dev-test.md)).
- 판정 모델은 처음 보는 원문 40건의 멀쩡한 결과 553쌍 중에서 위반으로 잘못 잡는 비율이 4.6%입니다(시드 다섯 개 평균, [기록](evals/results/2026-12-03-judge-v7.md)). 아직 높아서 기본으로 켜지 않았습니다.
- "추천"은 검사를 통과했다는 뜻이고 말투가 좋다는 뜻은 아닙니다. 말투는 팀원 세 명이 조건을 모른 채 따로 평가했습니다. 5점 척도에서 네 조건 모두 4.0을 넘었고(원문 3.92), 상대의 과거 표현을 참고한 C를 A보다 고른 비율은 68%였습니다. 평가자가 적고 서로 일치도가 낮아 방향만 읽습니다([기록](evals/results/2026-12-07-blind-eval.md)).

측정 기록: [evals/results/2026-11-27-v5-voice-dev16-repeat3.md](evals/results/2026-11-27-v5-voice-dev16-repeat3.md)

## Testing

- 백엔드 pytest 1,700여 개, 판정 모델 학습 코드(`ml/tests`), 웹 화면 단위 테스트
- PR마다 GitHub Actions에서 백엔드 테스트·lint, 데이터 파일 형식 검사가 돌고, 아이폰 앱은 macOS 러너에서 빌드합니다.

## Team

| 역할 | 담당 |
| --- | --- |
| 팀장 | 백엔드, LangGraph 워크플로, 검색, 평가 하니스, 배포, 웹·iOS 화면 |
| 팀원 3명 | 시나리오, 평가 사례·루브릭, 지식그래프 데이터 |

팀원 셋은 비전공자라, 평가 사례와 합성 대화를 CSV·마크다운으로 PR에 올리면 팀장이 검사 규칙과 실험에 연결하는 방식으로 나눴습니다. 형식이 틀린 파일은 CI가 먼저 막습니다.

## Documentation

- [심사위원용 실행 안내](docs/guides/reviewer-guide.md) · [리소스 링크 모음](docs/guides/resources.md): 모델·데이터·실험 기록 내려받는 곳
- [개발·운영 안내](docs/guides/dev.md): 로컬 실행, 배포, 명령어, 폴더 담당, 진행 상태
- [설계 문서](docs/design/project-design.md) · [결정 기록](docs/project/decisions.md) · [API](docs/guides/api.md) · [기여 방법](CONTRIBUTING.md)
