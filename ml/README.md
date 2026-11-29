# ml/ — 의미 보존 판정 모델 학습

고친 문장이 원문의 사실·부정·약속을 그대로 지켰는지 판정하는 분류 모델을 학습하고 평가하는 폴더입니다.
서비스 코드(`backend/app`)와 섞지 않으려고 따로 둡니다. 서비스가 쓰는 부분(모델 파일을 읽어 판정하는 코드)만
나중에 `backend/app/ai/`에 얇게 둡니다.

- 설계: [docs/design/ml-judge-design-2026-11-25.md](../docs/design/ml-judge-design-2026-11-25.md)
- 기반 모델 측정: [docs/design/ml-judge-bench-2026-11-25.md](../docs/design/ml-judge-bench-2026-11-25.md)

## 저장소에 넣지 않는 것

- **모델 파일과 학습 기록.** `ml/artifacts/`에만 씁니다. git이 무시합니다.
- **내려받은 공개 데이터셋.** `ml/data/raw/`에만 둡니다. git이 무시합니다.
- **실제 대화.** 어느 폴더에도 넣지 않습니다. 이 저장소는 공개 저장소입니다.
  저장소에 넣는 데이터는 합성 데이터와 그것을 만드는 스크립트뿐입니다.

## 폴더

```
ml/
  Dockerfile, docker-compose.yml   GPU 학습 이미지 (gpu-train:cu132)
  requirements.txt, .dockerignore  이미지에 들어가는 패키지 / 빌드에 requirements.txt만 보낸다
  common.py                        경로, 시드, 이 PC의 함정 두 가지 (아래)
  bench/                           환경 점검과 기반 모델 측정 스크립트
    check_gpu.py                   GPU 인식 → 행렬 곱 → 작은 학습(혼합 정밀도) → DataLoader 워커
    step1_download.py              기반 모델 내려받기, 크기·구조 보기
    step2_forward.py               문장 쌍 하나를 모델에 한 번 통과
    step3_gpu_bench.py             학습할 때 GPU 메모리와 속도
    step4_cpu_latency.py           CPU에서 판정 한 번에 걸리는 시간
    step5_klue_nli.py              KLUE-NLI로 실제 학습해 모델끼리 비교 (오래 걸린다)
  data/
    README.md                      데이터를 두는 규칙
    raw/<데이터셋 이름>/            내려받은 공개 데이터셋 (git이 무시)
  judges/                          판정기들 (규칙·임베딩·미세조정 모델·Claude를 같은 모양으로)
    data.py                        판정 데이터(JSONL) 읽기, 라벨 가중치, 묶음 겹침 검사
    finetuned.py                   학습한 모델로 판정 (`judge(원문, 고친 문장) → {라벨: 점수}`)
    rule.py                        기준선 1: 서비스의 검증 규칙을 라벨 넷으로 옮긴 것 (호스트에서만)
    embedding.py                   기준선 2: e5-small 임베딩 + 선형 분류기
  train.py                         판정 모델 학습 (라벨 4개, 시드마다 한 번)
  train_embedding.py               기준선 2의 분류기 학습 (몇 초)
  evaluate.py                      판정 모델 평가 (검증 묶음에서 문턱을 맞추고 시험 묶음으로 잰다)
  rule_passed.py                   서비스의 검증 규칙이 통과시킨 pair_id 목록 (호스트에서, 모델 호출 없음)
  data_report.py                   생성 결과 점검: 서로 닮은 초안, 토큰 길이 분포 (모델 호출 없음)
  configs/                         학습 설정
  artifacts/                       모델 파일, 학습 기록 (git이 무시)
```

### 합성 쌍 만들기

`python -m data.generate`가 묶음(초안) 하나에 호출 한 번으로 정상 쌍과 위반 쌍을 만듭니다. 설정은 둘입니다.

| 설정 | 묶음 나누기 | 구성 | 쓰임 |
|---|---|---|---|
| `configs/datagen-v1.json` | 80 / 10 / 10 | 모든 묶음이 정상 1~2 + 위반 3~4 | 처음 500쌍(코드가 도는지 보는 용도) |
| `configs/datagen-v2.json` | 62.5 / 12.5 / 25 | 학습 묶음은 v1과 같고, 검증·시험 묶음은 초안마다 정상 2 + 위반 1 | 본 데이터 |

오탐률 1%를 재려면 정상 쌍이 많아야 해서 v2는 검증·시험 묶음을 정상 쌍 위주로 만듭니다(`group.by_split`).
2,000묶음이면 시험 묶음이 정상 1,000 + 위반 500, 검증 묶음이 정상 500 + 위반 250입니다. 상황 틀을 나누는
방식이 달라 **v1과 v2의 결과를 섞어 쓰지 않습니다**(v1의 학습 틀이 v2의 시험 틀일 수 있습니다).

```bash
# 계획만 보기 (모델 호출 없음). 컨테이너 안이든 호스트든 ml/ 에서
python -m data.generate --provider anthropic --config configs/datagen-v2.json --groups 2000 --dry-run
# 평가용 묶음만 먼저: 계획은 그대로 두고 검증·시험 묶음의 초안만 만든다. 옵션을 떼면 학습 묶음을 이어 만든다
python -m data.generate --provider anthropic --config configs/datagen-v2.json --groups 2000 \
  --only-splits validation,test --dry-run
```

실제 생성(`--dry-run` 없이)은 `--yes-spend`와 `--max-calls`가 있어야 돌고, 예산 승인 뒤에만 돌립니다.

도는 동안 진행은 로컬 모니터로 봅니다. 생성기가 결과 파일 옆에 `.progress.json`을 묶음마다 덮어쓰고,
`monitor/datagen.html`이 2초마다 읽어 묶음 수·호출당 시간·남은 시간·토큰 사용량을 보여 줍니다(모델 호출 없음).

```bash
.venv/Scripts/python.exe -m http.server 8765 --bind 127.0.0.1 --directory ml   # 또는 미리보기 설정 ml-monitor
# http://localhost:8765/monitor/datagen.html?file=artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl
```

만든 뒤에는 검사기와 점검을 돌립니다. 둘 다 모델을 부르지 않습니다.

```bash
python -m data.generate.validate artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl   # 형식·라벨·묶음 겹침
# 같은 상황 틀에서 서로 닮은 초안(글자 3-gram 유사도)과, --tokenizer를 주면 토큰 길이(256 초과 쌍)
docker compose -f ml/docker-compose.yml run --rm train python data_report.py \
  --data artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl \
  --tokenizer artifacts/runs/intermediate-v1/skt__A.X-Encoder-base/model
```

### 판정 모델 학습과 평가

```bash
# 합성 쌍 만들기 (실제 모델 호출은 예산 승인 뒤에만 — data/generate/cli.py 머리말)
# 학습: 시드 5개. 결과는 ml/artifacts/runs/judge-v1/
docker compose -f ml/docker-compose.yml run --rm train python train.py --config configs/judge-v1.json
# 평가: 시드마다 문턱·위반 재현율·오탐률·라벨별·종류별 점수 → runs/judge-v1/eval.json
docker compose -f ml/docker-compose.yml run --rm train python evaluate.py --run judge-v1

# 규칙 통과 목록: 서비스의 검증 규칙(backend/app/ai/validation.py)을 쌍마다 돌린다. 호스트에서 돈다
# (학습 컨테이너에는 backend/가 없다). 결과는 데이터 파일 옆 <이름>.rule-passed.txt / .json
.venv/Scripts/python.exe ml/rule_passed.py --data artifacts/data/datagen-v1/synthetic-v1-seed42.jsonl
# 그 목록의 쌍만으로 같은 숫자를 한 번 더 (eval.json의 test_rule_passed = 규칙이 놓친 위반을 잡는 비율)
docker compose -f ml/docker-compose.yml run --rm train python evaluate.py --run judge-v1 \
  --rule-passed artifacts/data/datagen-v1/synthetic-v1-seed42.rule-passed.txt
```

견줄 기준선 둘도 같은 평가로 잽니다. 결과는 각자의 `runs/<run>/eval.json`에 같은 모양으로 남습니다.

```bash
# 기준선 1 — 규칙: 학습이 없어 데이터를 직접 준다. backend/가 보이는 호스트에서 돈다
.venv/Scripts/python.exe ml/evaluate.py --judge rule --run rule-v1 \
  --data artifacts/data/datagen-v1/synthetic-v1-seed42.jsonl
# 기준선 2 — 임베딩 + 선형 분류기: 학습 → 평가 (컨테이너)
docker compose -f ml/docker-compose.yml run --rm train python train_embedding.py \
  --data artifacts/data/datagen-v1/synthetic-v1-seed42.jsonl --run-name embedding-v1
docker compose -f ml/docker-compose.yml run --rm train python evaluate.py --run embedding-v1
```

규칙은 점수가 0 아니면 1이라 문턱을 오탐률에 맞출 수 없습니다. 규칙의 실제 동작은 `test_at_0.5`(문턱 0.5)의
숫자이고, 다른 판정기도 같은 칸을 함께 적습니다.

규칙 통과 목록은 상대 설정 없이 만듭니다. 규칙이나 데이터 파일이 바뀌면 다시 만들고, 요약(`.json`)의
규칙 버전과 데이터 해시로 어느 것에서 나온 목록인지 확인합니다.

평가의 `warnings`를 먼저 봅니다. 정상 쌍이 적으면 오탐률 1%를 맞출 수 없어 문턱이 "검증 묶음에서
오탐 0"인 값이 되고, 그때의 재현율은 설계서가 말한 숫자가 아닙니다(정상 쌍 100개에 오탐 1개가 1%입니다).

## 실행

명령은 저장소 맨 위에서 칩니다. 컨테이너 안에서는 `ml/`이 `/work`입니다.

```bash
# GPU 점검 (bench/check_gpu.py). 마지막 줄이 "정상: GPU 학습 환경이 동작합니다"면 된 것
docker compose -f ml/docker-compose.yml run --rm train

# 스크립트 실행. 경로는 ml/ 기준
docker compose -f ml/docker-compose.yml run --rm train python bench/step2_forward.py
docker compose -f ml/docker-compose.yml run --rm train python bench/step3_gpu_bench.py klue/roberta-large

# 셸
docker compose -f ml/docker-compose.yml run --rm train bash

# 이미지 빌드. gpu-train:cu132가 이미 있으면 필요 없다 (docker images gpu-train)
docker compose -f ml/docker-compose.yml build
```

Git Bash에서 `/work/...`처럼 `/`로 시작하는 경로를 인자로 넘기면 Windows 경로로 바뀝니다.
상대 경로(`bench/...`)를 쓰거나 앞에 `MSYS_NO_PATHCONV=1`을 붙입니다.

호스트의 `.venv`로는 돌리지 않습니다. 이 PC는 Smart App Control이 서명 없는 `.pyd`를 막아 torch를
불러오지 못합니다. torch가 필요한 것은 전부 컨테이너에서 돌립니다.

### 이미지와 모델 캐시

- compose 프로젝트 이름을 `gpu-train`으로 고정했습니다. 예전 폴더(`dev/gpu-train`)에서 만든 이미지
  `gpu-train:cu132`와 모델을 받아 둔 볼륨 `gpu-train_hf-cache`를 그대로 이어 씁니다.
- 내려받은 모델·데이터셋 캐시는 볼륨(`/cache/huggingface`)에 남습니다. `ml/` 폴더에는 생기지 않습니다.
- 패키지를 더하려면 `requirements.txt`를 고치고 빌드합니다. PyTorch는 백엔드와 같은 2.15.0의 CUDA 13.2
  빌드이고, 호스트 드라이버가 그보다 새 버전이어야 합니다.

## 새 스크립트를 쓸 때

`PYTHONPATH=/work`라서 어느 폴더의 스크립트든 `common`을 바로 가져옵니다.

```python
from common import RAW_DATA_DIR, artifact_dir, cap_gpu_memory, set_seed, uses_token_type_ids

set_seed(42)
cap_gpu_memory()                              # 모델을 GPU에 올리기 전에 한 번
out_dir = artifact_dir("runs", "roberta-base-seed42")   # ml/artifacts/runs/... 를 만들어 돌려준다
enc = tokenizer(a, b, return_token_type_ids=uses_token_type_ids(model.config), ...)
```

측정하다 걸려 넘어진 것들입니다. 앞의 둘은 `common.py`에 들어 있으니 다시 짜지 말고 가져다 씁니다.

1. **문장 번호(`token_type_ids`).** RoBERTa는 번호를 0 하나만 알아서(`type_vocab_size=1`) 토크나이저가 준
   값을 그대로 넘기면 GPU에서 `device-side assert`로 멈춥니다. ModernBERT(A.X Encoder)와 KF-DeBERTa도
   넘기지 않습니다. → `uses_token_type_ids(config)` / `drop_token_type_ids(enc, config)`
2. **GPU 메모리 상한.** Windows에서는 전용 메모리가 넘쳐도 오류 없이 공유 메모리로 넘어가 수십 배
   느려집니다. → `cap_gpu_memory()`가 (비어 있는 양 − 0.5GB)로 상한을 걸어 넘치면 바로 메모리 부족 오류가
   나게 합니다.
3. **반정밀도로 저장된 가중치.** A.X Encoder가 그렇습니다. 모델끼리 같은 조건으로 견주려면 올릴 때
   `.float()`를 붙입니다. (`common.py`에는 없습니다.)

## 검사

저장소 전체와 같은 규칙(`ruff.toml`)을 씁니다. CI가 `ml/`도 봅니다.

```bash
.venv/Scripts/python.exe -m ruff format ml
.venv/Scripts/python.exe -m ruff check ml
```
