# Persona_ize

[![CI](https://github.com/SkyWith628/persona-ize/actions/workflows/ci.yml/badge.svg)](https://github.com/SkyWith628/persona-ize/actions/workflows/ci.yml)

받는 사람에 맞게 메시지 말투를 바꿔 주되, 날짜·약속·의도는 바꾸지 않는 AI 첨삭 서비스입니다.

![첨삭 화면](docs/images/demo-compose.png)

## Overview

같은 말이라도 팀장님께 보낼 때와 친구에게 보낼 때는 다르게 써야 합니다. 그런데 AI에게 다듬어 달라고 하면 "내일 오전까지"가 "최대한 빨리"로 바뀌는 일이 생깁니다. Persona_ize는 다시 쓴 문장이 원문의 사실을 지켰는지 코드로 검사하고, 통과한 결과만 보여 줍니다. 보내는 건 항상 사용자가 직접 합니다.

| | |
| --- | --- |
| 기간 | 2026.11 ~ 진행 중 |
| 팀 | 4인, 팀장 (개발 전담) |
| 목적 | 고려대학교 지능정보 아카데미 8기 최종 프로젝트 (2026-12-21 경진대회 출품) |

## Features

- **상대별 말투**: 상대마다 존댓말 정도, 호칭, 쓰지 않을 표현을 정해 두면 그에 맞춰 다시 씁니다.
- **사실 보존 검사**: 원문의 날짜, 숫자, 약속이 결과에 남아 있는지 규칙으로 확인합니다. 실패하면 한 번 다시 쓰고, 그래도 안 되면 원문을 그대로 돌려줍니다.
- **대화 가져오기**: 카카오톡·텔레그램 대화를 올리면 개인정보 패턴을 가리고, 내가 쓰던 말투를 읽어 설정 값을 제안합니다. 이 제안에는 모델을 쓰지 않습니다.
- **여러 화면**: PC 웹, 모바일 웹, 운영 대시보드, 아이폰 앱(SwiftUI)

## Tech Stack

| 영역 | 사용 기술 |
| --- | --- |
| Backend | Python, FastAPI, LangGraph, Claude API |
| Data | PostgreSQL + pgvector, Neo4j (Graphiti) |
| Frontend | 빌드 없는 ES 모듈 웹 앱, SwiftUI |
| Infra | Docker Compose, Caddy (HTTPS), GitHub Actions |

## Getting Started

API 키와 DB 없이, 가짜 모델과 메모리 저장소로 바로 띄울 수 있습니다.

```bash
cp .env.example .env
# .env에서 DATABASE_URL, NEO4J_URI 값을 비웁니다 (LLM_PROVIDER=fake는 기본값)
python -m venv .venv && .venv/bin/pip install -e "backend[dev]"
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
다른 모델에게 "뜻이 바뀌었나" 판정을 맡기는 방법도 있었지만, 판정 자체가 틀릴 수 있고 호출 비용이 두 배가 됩니다. 날짜·숫자·약속처럼 문자열로 확인할 수 있는 것은 규칙으로 검사했습니다. 대신 규칙이 놓치는 미묘한 의미 변화는 잡지 못합니다. 이 부분은 작은 판정 모델로 보완하는 [설계안](docs/design/ml-judge-design-2026-11-25.md)을 써 두었습니다.

**2. 실패하면 원문을 돌려줍니다.**
재시도를 여러 번 하면 결국 통과하는 결과가 나오긴 하지만, 응답이 느려지고 비용이 늘어납니다. 재생성은 한 번으로 제한하고, 그래도 실패하면 원문을 그대로 둡니다. 틀린 추천보다 추천이 없는 쪽이 사용자에게 덜 위험하다고 판단했습니다.

**3. 맥락을 얼마나 넣을지는 실험으로 정했습니다.**
대화 그래프(Neo4j)까지 넣는 게 가장 좋을 거라 예상했지만, 측정해 보니 토큰은 1.62배 쓰는데 나아진 사례는 적었습니다. 아래 Evaluation 결과를 보고 기본 조건을 정했습니다.

## Evaluation

16개 사례를 네 조건으로 3번씩, 총 192회 돌렸습니다.

| 조건 | 추가 맥락 | 추천 / 원문 유지 | 지연 중앙값 |
| --- | --- | --- | --- |
| A | 없음 | 48 / 0 | 3.2초 |
| B | 상대별 말투 설정 | 48 / 0 | 3.0초 |
| C | 내가 예전에 쓴 표현 (pgvector) | 48 / 0 | 3.9초 |
| D | 대화 맥락 그래프 (Neo4j) | 46 / 2 | 5.0초 |

- 원문 유지 2건과 재생성 5건은 모델이 아니라 검사 규칙이 문장을 잘못 읽은 경우였습니다(이모지 뒤의 "보낼게"를 못 읽음, "그날 이사"를 직함으로 읽음). 규칙 두 개를 고친 뒤 해당 3개 사례를 36회 다시 돌려 모두 통과했습니다.
- 그래프가 필요하다고 본 5개 사례 중 D가 C보다 나았던 건 1개였습니다.
- "추천"은 검사를 통과했다는 뜻이고 말투가 좋다는 뜻은 아닙니다. 사람이 보는 블라인드 평가는 진행 중입니다.

측정 기록: [evals/results/2026-11-24-dev16-repeat3.md](evals/results/2026-11-24-dev16-repeat3.md)

## Testing

- 백엔드 pytest 1,650개, 웹 화면 단위 테스트
- PR마다 GitHub Actions에서 백엔드 테스트·lint, 데이터 파일 형식 검사가 돌고, 아이폰 앱은 macOS 러너에서 빌드합니다.

## Team

| 역할 | 담당 |
| --- | --- |
| 팀장 | 백엔드, LangGraph 워크플로, 검색, 평가 하니스, 배포, 웹·iOS 화면 |
| 팀원 3명 | 시나리오, 평가 사례·루브릭, 지식그래프 데이터 |

팀원 셋은 비전공자라, 평가 사례와 합성 대화를 CSV·마크다운으로 PR에 올리면 팀장이 검사 규칙과 실험에 연결하는 방식으로 나눴습니다. 형식이 틀린 파일은 CI가 먼저 막습니다.

## Documentation

- [개발·운영 안내](docs/guides/dev.md): 로컬 실행, 배포, 명령어, 폴더 담당, 진행 상태
- [설계 문서](docs/design/project-design.md) · [결정 기록](docs/project/decisions.md) · [API](docs/guides/api.md) · [기여 방법](CONTRIBUTING.md)
