# 심사위원용 실행 안내

처음 보는 PC에서 이 저장소를 받아 실행하고 확인하는 순서입니다. **API 키 없이** 화면과 흐름 전체를 볼 수 있고,
키가 있으면 실제 모델의 첨삭까지 볼 수 있습니다.

- 1~3은 2026-12-01에 새 폴더에 저장소를 clone해 그대로 따라 해 확인했습니다(Windows 11, Docker Desktop 4.98. 첫 빌드 3분 50초).

## 준비물

| 무엇 | 메모 |
|---|---|
| Docker Desktop (Compose 포함) | Windows는 WSL 2 필요. 설치가 처음이면 [docker/README.md](../../docker/README.md) |
| 디스크 10GB, 메모리 8GB 이상 | 서버 이미지가 3GB(임베딩 모델 포함)입니다 |
| 비어 있는 포트 8000 · 5432 · 7474 · 7687 | 다른 프로그램이 쓰고 있으면 컨테이너가 뜨지 않습니다 |
| (선택) Anthropic API 키 | 실제 첨삭을 볼 때만. 없으면 가짜 모델이 초안을 그대로 돌려줍니다 |
| (선택) NVIDIA GPU | 학습을 다시 돌려 볼 때만. 서비스 실행에는 필요 없습니다 |

## 1. 띄우기 (명령 셋)

```bash
git clone https://github.com/SkyWith628/persona-ize.git persona-ize
cd persona-ize
cp .env.example .env                    # Windows PowerShell: Copy-Item .env.example .env
docker compose up -d --build            # 첫 빌드 4~6분. 데이터베이스 준비(마이그레이션)까지 자동
```

`.env.example`의 기본값은 가짜 모델(`LLM_PROVIDER=fake`)입니다. 아무것도 고치지 않아도 뜹니다.

## 2. 떴는지 확인

```bash
curl "http://localhost:8000/healthz?deep=true"
# {"status":"ok","llm_provider":"fake",...,"checks":{"postgres":"ok","neo4j":"ok"}}
```

브라우저에서 <http://localhost:8000> 을 열고 **가입**(아이디와 비밀번호만)하면 첨삭 화면이 나옵니다.
서버가 뜬 직후 10초쯤은 임베딩 모델을 읽느라 첫 요청이 느릴 수 있습니다.

## 3. 흐름 전체를 한 번에 확인 (모델 호출 없음, 3초)

가입 → 상대 만들기 → 대화 가져오기 → 조건 B·C·D 첨삭 → 말투 제안 → 이력 → 내 데이터 → 계정 삭제까지
30단계를 차례로 눌러 보는 검사입니다. 임시 계정을 만들고 끝에 지웁니다.

```bash
python scripts/demo_check.py --base-url http://127.0.0.1:8000     # 파이썬 3.11 이상, 설치할 것 없음
# 시연 흐름 통과 — 통과 30, 실패 0, 건너뜀 0, 주의 0
```

파이썬이 없으면 컨테이너로 같은 흐름을 돌립니다(서버를 거치지 않고 앱을 직접 부릅니다).

```bash
docker compose --profile test run --rm test pytest -q -s -p no:cacheprovider tests/test_demo_flow.py
```

가짜 모델은 초안을 그대로 돌려주므로, 이 검사는 **경로가 끊기지 않는지**만 봅니다. 문장이 실제로 다듬어지는
모습은 4번이나 발표 영상에서 볼 수 있습니다.

## 4. 실제 모델로 보기 (선택, API 비용 발생)

`.env`에서 두 줄을 고치고 서버만 다시 띄웁니다.

```bash
LLM_PROVIDER=anthropic
ANTHROPIC_API_KEY=<키>
```

```bash
docker compose up -d backend
```

첨삭 한 번에 3~5초, 비용은 요청당 수 원 수준입니다. 시연 장면과 넣을 초안은 [demo-script.md](demo-script.md)에 있습니다.
대화를 가져오면 그래프 수집이 뒤에서 돌며 메시지마다 모델을 부릅니다 — 비용을 피하려면 `.env`에서 `NEO4J_URI=`를 비웁니다.

## 5. 의미 보존 판정 모델 켜기 (선택)

규칙 검증을 통과한 첨삭을 직접 학습한 모델이 한 번 더 보는 단계입니다(발표 22~25쪽). 기본은 꺼져 있고(`JUDGE_MODE=off`),
발표 시연은 경고만 붙이는 `warn`으로 합니다. 오탐률이 아직 높아 기본으로 켜지 않은 까닭은 발표 25쪽에 있습니다.

1. 서비스 모델(judge-v7 시드 46)을 Hugging Face 공개 저장소 [skywith628/persona-ize-judge](https://huggingface.co/skywith628/persona-ize-judge)에서
   저장소의 `models/judge/`로 내려받습니다(570MB, 로그인 필요 없음).
   ```bash
   pip install huggingface_hub
   python -c "from huggingface_hub import snapshot_download; snapshot_download('skywith628/persona-ize-judge', local_dir='models/judge')"
   ```
   폴더 안에 `config.json` · `model.safetensors` · `tokenizer.json` · `tokenizer_config.json` · `judge.json`이 있어야 합니다.
2. `.env`에 적습니다.
   ```bash
   JUDGE_MODE=enforce                # warn이면 경고만 붙입니다
   JUDGE_MODEL_DIR=/models/judge     # 컨테이너 안의 경로 (compose가 ./models 를 /models 로 붙입니다)
   ```
3. `docker compose up -d backend` 뒤 로그에 `meaning judge loaded mode=enforce …`가 보이면 켜진 것입니다
   (`docker compose logs backend | grep judge`).

켜면 뜻이 달라진 첨삭(원문에 없던 사정을 덧붙임, 약속을 약하게 바꿈)을 다시 만들고, 또 걸리면 원문을 유지합니다.
모델을 읽는 데 6초, 판정은 CPU에서 문장 쌍 하나에 50ms 안팎입니다.

## 6. 코드와 학습을 확인하는 곳

| 보고 싶은 것 | 위치 |
|---|---|
| 첨삭 워크플로 (분석 → 검색 → 생성 → 검증 → 추천/원문 유지) | `backend/app/ai/workflow.py` |
| 사실 보존 규칙 검증 | `backend/app/ai/validation.py` · `backend/app/ai/preserve.py` |
| 판정 모델을 서비스에서 부르는 곳 | `backend/app/ai/judge.py` |
| 판정 모델 학습·평가·비교 실험 | [ml/README.md](../../ml/README.md) |
| 학습 데이터 만들기(합성)와 규칙 기반 보강 | `ml/data/generate/` · `ml/augment_address.py` · `ml/augment_politeness.py` |
| 판정 모델 켬·끔 실측(발표 28쪽) | [evals/results/2026-12-01-judge-on-off.md](../../evals/results/2026-12-01-judge-on-off.md) |
| 평가 하네스 — 생성 모델을 고정하고 조건·판정 모드만 바꿔 돈다(발표 27쪽) | `evals/run_eval.py` |
| 다른 회사 모델로 만든 시험 쌍으로 교차 검증(발표 25·27쪽) | [external-model-data.md](external-model-data.md) · `ml/data/generate/external.py` |
| 발표 자료의 주장과 코드 위치 대응표 | [코드 정리 페이지](code-map.md) |
| 아이디어 경진대회 기획안 대비 달라진 점 | [idea-to-implementation.md](idea-to-implementation.md) |
| 코랩 A100에서 판정 모델을 다시 학습 | [ml/colab/train_judge_a100.ipynb](../../ml/colab/train_judge_a100.ipynb) |
| API 목록 | [api.md](api.md) |
| 데이터·모델·영상 등 내려받는 곳 모음 | [resources.md](resources.md) |

학습 데이터·학습 기록·비교 실험 결과(표와 그림)를 내려받는 곳: [구글 드라이브 `persona-ize-ml`](https://drive.google.com/drive/folders/14PNL0pCVL8Rz1A23ZBVJ1LqXUZ7LH2zh?usp=sharing) (보기 전용, 합성 자료만)
코랩 A100(40GB) 기준 학습 시간: 전체 약 53분 — 중간 과제(KorNLI·KLUE) 47.6분, 판정 모델 시드 5개 5.0분, 평가 0.4분(12/3 실행, 노트북이 드라이브에 남기는 `colab-timings.json`). 노트북은 judge-v5 설정을 재현한다(서비스 모델은 12/4부터 judge-v7 시드 46).

## 7. 테스트

```bash
docker compose --profile test run --rm test pytest -q -p no:cacheprovider     # 백엔드 (약 2분)
docker run --rm -v "$PWD:/repo" -w /repo node:22-alpine \
  node --experimental-default-type=module --test "backend/app/web/tests/*.test.js"   # 화면 단위 테스트
```

판정 모델 쪽 테스트(`ml/tests`)는 파이썬 환경이 필요합니다 — [ml/README.md](../../ml/README.md)의 "검사".

## 8. 끄기

```bash
docker compose down        # 데이터는 남습니다
docker compose down -v     # 데이터(볼륨)까지 지웁니다
```

## 막히면

| 증상 | 원인과 해결 |
|---|---|
| `port is already allocated` | 5432·8000 등을 다른 프로그램이 쓰고 있습니다. 그 프로그램을 끄거나 `docker-compose.yml`의 왼쪽 포트 번호를 바꿉니다 |
| 화면이 뜨다 말거나 로그인 직후 튕김 | 같은 `localhost`에 다른 포트의 서버를 함께 열면 쿠키가 겹칩니다. 다른 탭을 닫습니다 |
| 첫 첨삭이 10초쯤 걸림 | 임베딩 모델을 읽는 중입니다. 로그에 `embedder warmed up`이 뜬 뒤에는 빨라집니다 |
| `JUDGE_MODE를 켜려면 JUDGE_MODEL_DIR…` 로 시작하지 않음 | 5번의 2를 확인합니다. 모델 폴더가 없거나 `judge.json`이 없으면 시작에서 멈춥니다 |
