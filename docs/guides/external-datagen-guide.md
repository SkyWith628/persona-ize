# 다른 회사 모델로 판정 모델 시험 쌍 만들기

의미 보존 판정 모델(`ml/`)이 **Claude가 쓴 문장의 버릇**을 외운 것인지, **뜻이 달라졌는가**를 배운 것인지 가리려고,
학습 데이터를 만든 것과 같은 계획·같은 지침을 다른 회사 모델에 주고 시험 쌍을 만들게 한다. 바뀌는 것은 문장을 쓴
모델 하나뿐이다. 발표 자료에서는 "생성 모델은 고정하고, 데이터를 만든 모델은 바꿔 본다"는 장이 이 결과를 쓴다.

모델 호출 없이 돌아가는 앞뒤 도구는 저장소에 있다(`ml/data/generate/external.py`, `--provider file`).
**다른 회사 SDK를 부르는 코드는 이 저장소에 넣지 않는다**(저장소 규칙). 호출은 저장소 밖에서 한다.

## 한눈에

| 단계 | 누가·어디서 | 명령·결과 |
|---|---|---|
| 1. 요청 파일 | 아무 PC (`ml/`) | `external export` → `requests-v2-test150.jsonl` (150줄) |
| 2. 다른 회사 모델 호출 | 저장소 밖 | 회사마다 `responses-<이름>.jsonl` (150줄) |
| 3. 받아들이기 | 아무 PC (`ml/`) | `data.generate --provider file` → 판정 데이터 JSONL + 버린 쌍 |
| 4. 짝짓기 | 아무 PC (`ml/`) | `external pair` → 같은 묶음의 Claude 쌍 / 다른 모델 쌍 |
| 5. 채점 | 데스크탑 (판정 모델 파일이 있는 곳) | `score_pairs.py` → 재현율·오탐률 |

1·3·4단계는 모델을 부르지 않고 표준 라이브러리만 쓴다. 5단계는 학습한 모델을 읽으므로 `ml/artifacts/`가 있는
데스크탑에서 한다.

## 무엇을 얼마나

- **시험 묶음만** 만든다. 학습에 쓴 상황 틀과 겹치지 않는 12개 틀이다. Claude가 같은 계획으로 만든 시험 쌍
  (`artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl`의 `test`)이 이미 있으므로 Claude 쪽은 다시 만들지 않는다.
- 회사마다 **150초안 = 450쌍**(초안마다 정상 2 + 위반 1, 위반 150쌍·정상 300쌍). 전체 재측정이 아니라
  "방향이 같은가"를 보는 크기다. 위반 150쌍이면 재현율 90% 근처의 95% 구간이 ±5%p쯤이다.
- 회사는 **두 곳**, 서로 다른 회사의 상위 모델. Anthropic 모델은 빼고, 판정 모델의 기반(SKT A.X-Encoder)과 같은
  계열인 A.X 생성 모델도 피한다 — 같은 계열이면 "비슷한 데이터를 봐서 잘 맞았다"는 의심을 받는다.
- 묶음 이름(`syn2-000001` 등)은 Claude 시험 쌍과 같다. 그래서 같은 상황·같은 망가뜨릴 종류를 두고 두 모델이 쓴
  문장을 묶음 단위로 나란히 놓을 수 있다.

## 지킬 것

- **이 데이터는 시험에만 쓴다. 학습에 섞지 않는다.** 시험지를 학습에 넣으면 시험이 무의미해지고, 많은 회사의
  약관이 출력으로 다른 모델을 학습시키는 것을 제한한다(쓰는 회사의 약관을 한 번 읽는다).
- 만드는 것은 지어낸 문장뿐이다(지침이 실제 이름·회사·전화번호를 쓰지 말라고 한다). 실제 대화를 넣지 않는다.
- API 키는 저장소·`.env`·응답 파일에 넣지 않는다. 응답 파일은 `ml/artifacts/data/external/`(git이 무시)이나
  프로젝트 파일에 둔다. **저장소는 공개다.**
- 회사마다 **모델 이름(버전까지)·호출한 날짜·설정**(온도, 추론 깊이, 구조화 출력을 썼는지)을 적어 둔다.
  발표의 표에 그대로 들어간다.

## 1. 요청 파일

프로젝트 파일 `external-datagen/`에 만들어 둔 것을 그대로 써도 된다. 직접 만들려면 `ml/`에서:

```bash
python -m data.generate.external export --config configs/datagen-v2.json --groups 2000 --seed 42 \
    --only-splits test --limit 150 --out artifacts/data/external/requests-v2-test150.jsonl
```

나오는 파일 셋:

| 파일 | 내용 |
|---|---|
| `requests-v2-test150.jsonl` | 한 줄에 요청 하나: `group_id`, `split`, `system`(지침, 150줄 모두 같다), `user`(이 묶음의 계획) |
| `requests-v2-test150.schema.json` | 응답 JSON의 모양(JSON Schema) |
| `requests-v2-test150.plan.json` | 어느 설정·씨앗·프롬프트에서 나온 요청인가(설정 `datagen-v2`, 프롬프트 `datagen-v1`) |

`--groups 2000 --seed 42`는 Claude 시험 쌍을 만들 때의 값이다. 바꾸면 묶음 이름은 같아도 내용이 달라진다.

## 2. 다른 회사 모델 호출 (저장소 밖)

줄마다 한 번 부른다.

- `system` → 시스템 지시(system / developer / system instruction 칸), `user` → 사용자 메시지.
- 응답은 `schema.json` 모양의 JSON 객체 하나다. 그 회사 API에 **구조화 출력(JSON Schema 지정)** 기능이 있으면
  그 칸에 `schema.json`을 넣는다. 없으면 JSON 모드를 켜고, `user` 끝에 다음 한 문단을 붙인다(붙였다고 기록한다):

  > 아래 JSON Schema에 맞는 JSON 객체 하나만 답합니다. 설명이나 코드 울타리를 붙이지 않습니다.
  > (이어서 schema.json 내용)

- 온도·추론 깊이는 그 모델의 기본값으로 둔다. 바꿨다면 기록한다.
- 출력 길이 상한은 4,000토큰이면 넉넉하다(추론 토큰을 따로 세는 모델은 그만큼 더).
- 실패·거절·잘린 응답은 **줄을 쓰지 않는다**(한 번 다시 시도해도 된다). 빠진 묶음은 3단계가 건너뛴다.
- 크기 어림: 요청 하나에 입력 4천~8천 토큰(지침 4,900자가 매번 같으니 캐시가 되는 API면 싸진다), 출력 500~700토큰
  안팎(추론 토큰 제외). 150번이면 입력 100만 토큰 안팎이다.

응답 파일(`responses-<이름>.jsonl`) 한 줄의 모양:

```json
{"group_id": "syn2-000001", "model": "<모델 이름과 버전>", "output": {"draft": "…", "faithful": "…", "restyled": "…", "corrupted": [{"slot": 1, "subtype": "subject_changed", "rewritten": "…", "labels": {"fact_changed": false, "negation_flipped": false, "commitment_changed": true, "fact_added": false}}]}}
```

- `output`은 객체 그대로 넣어도 되고, 모델이 돌려준 글자 그대로(JSON 문자열, 앞뒤 ```json 울타리가 있어도 된다)
  넣어도 된다. 3단계가 읽는다.
- `usage`(정수 값만, 예: `{"input_tokens": 5200, "output_tokens": 640}`)를 넣으면 사용량으로 더한다. 없어도 된다.
- 같은 `group_id`를 두 번 쓰면 파일 전체를 거부한다.

호출 코드의 뼈대(어느 언어든 같은 흐름이다. `call_model`만 그 회사 SDK로 채운다):

```python
import json

schema = json.load(open("requests-v2-test150.schema.json", encoding="utf-8"))
done = set()
try:
    done = {json.loads(l)["group_id"] for l in open("responses-model-a.jsonl", encoding="utf-8") if l.strip()}
except FileNotFoundError:
    pass
with open("responses-model-a.jsonl", "a", encoding="utf-8") as out:
    for line in open("requests-v2-test150.jsonl", encoding="utf-8"):
        req = json.loads(line)
        if req["group_id"] in done:
            continue  # 끊겼다 다시 돌리면 이어서
        try:
            text, usage = call_model(system=req["system"], user=req["user"], schema=schema)  # ← 채울 곳
        except Exception as exc:
            print(req["group_id"], "실패", type(exc).__name__)
            continue
        out.write(json.dumps({"group_id": req["group_id"], "model": "<모델 이름>", "output": text,
                              "usage": usage}, ensure_ascii=False) + "\n")
        out.flush()
```

배치 API(요청을 파일로 올리고 나중에 받는 방식)를 써도 된다. 받은 결과를 위 모양으로 바꿔 적기만 하면 된다.

## 3. 받아들이기 (같은 검사를 거친다)

`ml/`에서. `--source-name`은 소문자·숫자·`.`·`-`로 된 짧은 이름이다(결과의 `source`가 `external-<이름>`이 된다).

```bash
python -m data.generate --provider file --config configs/datagen-v2.json --groups 2000 --seed 42 \
    --only-splits test --responses artifacts/data/external/responses-model-a.jsonl \
    --source-name model-a --out artifacts/data/external/model-a.jsonl
python -m data.generate.validate artifacts/data/external/model-a.jsonl
```

- 응답이 있는 묶음만 만든다. Claude 결과를 만들 때와 같은 검사를 거친다: 정상 문장이 초안과 같으면 묶음을 버리고,
  모델이 붙인 라벨이 계획과 다르거나 종류가 다르거나 다른 문장과 겹치는 위반 문장은 버린다.
  **정답은 모델이 붙인 것이 아니라 계획이 정한 것**이다.
- 버린 것은 `model-a.jsonl.rejects.jsonl`에 이유와 함께 남는다. **버린 비율도 결과다**(그 모델이 지침을 얼마나
  따랐나). 3할을 넘으면 지침을 잘못 넘겼는지(시스템 칸이 빠졌는지, 스키마가 달랐는지)부터 본다.
- 같은 명령을 다시 돌리면 이미 쓴 묶음은 건너뛴다.

## 4. 짝짓기

두 모델이 모두 살아남은 묶음만 남겨, 같은 시험지 위에서 견준다.

```bash
python -m data.generate.external pair --base artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl \
    --other artifacts/data/external/model-a.jsonl --out artifacts/data/external/paired-model-a
```

`paired-model-a/base.jsonl`(Claude 쌍), `other.jsonl`(model-a 쌍), `pair.json`(묶음 수·쌍 수·위반 수)이 나온다.

## 5. 채점 (데스크탑)

서비스에 싣는 판정 모델(judge-v5)로 두 파일을 같은 문턱(Claude 검증 묶음에서 오탐률 1%에 맞춘 것)으로 잰다.
입력이 `.jsonl`이면 같은 파일의 라벨이 정답이 된다.

```bash
docker compose -f ml/docker-compose.yml run --rm train python score_pairs.py --run judge-v5 \
    --csv artifacts/data/external/paired-model-a/base.jsonl --labels artifacts/data/external/paired-model-a/base.jsonl
docker compose -f ml/docker-compose.yml run --rm train python score_pairs.py --run judge-v5 \
    --csv artifacts/data/external/paired-model-a/other.jsonl --labels artifacts/data/external/paired-model-a/other.jsonl
```

결과는 `artifacts/runs/judge-v5/scored-base.json`·`scored-other.json`의 `against_labels.per_seed`(시드별 재현율·
오탐률)다. 두 번째 회사는 폴더 이름을 바꿔 같은 순서로 한다(`scored-*` 파일 이름이 겹치므로 돌린 뒤 옮겨 둔다).

## 결과 읽기 (미리 정해 둔다)

| 다른 회사 쌍에서 | 읽는 법 |
|---|---|
| 재현율·오탐률이 같은 묶음의 Claude 쌍과 몇 %p 안 | "판정 결론은 데이터를 만든 모델에 기대지 않는다" |
| 재현율이 크게 떨어짐 | 판정 모델이 Claude가 위반을 만드는 방식(어휘·자리)을 외웠다 — 9장 "지름길"에 한 줄 더 |
| 오탐률이 크게 오름 | 그 모델의 정상 첨삭 꼴(맺음말·호칭·문장 순서)을 처음 본 것 — 보강 후보 |

- Claude 쌍의 숫자는 전체 시험 묶음 숫자(재현율 99.4%)가 아니라 **짝지은 묶음만의 숫자**를 쓴다.
- 이 프롬프트(`datagen-v1`)로 만든 "거의 같게" 위반은 말투가 초안 그대로라 쉽게 맞힐 수 있다(`ml/README.md`).
  두 모델에 똑같이 해당하므로 견주는 데는 문제가 없지만, 절대값을 말할 때는 그 쌍(`meta.hard == "minimal_edit"`)을
  뺀 숫자도 함께 본다.
- 발표 자료의 자리: 점수표 ⑤번 줄, "검증 설계" 장의 표.

## 넘겨 줄 것

프로젝트 파일 `external-datagen/`에 회사마다:

1. `responses-<이름>.jsonl`
2. 한 줄 메모: 모델 이름(버전), 호출 날짜, 설정(온도·추론 깊이·구조화 출력/JSON 모드·`user`에 문단을 붙였는지),
   실패해서 빠진 묶음 수

이것만 있으면 3~5단계는 이어서 진행한다(5단계는 데스크탑).
