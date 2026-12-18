# 다른 회사 모델로 합성 데이터 만들기 — 교차 검증 지침서

2026-12-02 작성. 다른 회사의 모델(예: OpenAI GPT 계열, Google Gemini 계열)로 합성 데이터를 만들어 와서,
지금의 평가 파이프라인에 **그대로** 넣는 순서를 적는다. 코드는 몰라도 2·3·4장만 따라 하면 데이터를 만들 수 있고,
5장 이후의 명령은 데스크탑(모델 파일·API 키가 있는 PC)에서 돈다.

## 1. 왜 하나 — "모델 고정"을 가정이 아니라 실험 설계로

우리 하니스(검색 → 프롬프트 조립 → 생성 → 규칙 검증 → 판정 모델 → 원문 유지)는 **첨삭 모델을 하나로 묶어 둔
상태**에서 설계·측정했다. 하니스가 바꾸는 효과(A/B/C/D, 판정 모델 켬·끔)만 재려고 생성 모델을 통제변수로
둔 것이다. 이 말에는 바로 "그 모델, 그 데이터에서만 되는 것 아니냐"는 질문이 따라온다. 지금 Claude에 기대는
곳이 셋 있다.

| 기대는 곳 | 지금 | 이 지침서로 바꾸는 것 |
|---|---|---|
| 판정 모델의 학습·시험 쌍 | 전부 Claude가 만든 합성 쌍(`ml/data/generate`) | **트랙 1**: 같은 계획·같은 프롬프트로 다른 모델이 만든 시험 쌍 |
| 평가 사례·과거 대화 | Claude 세션과 함께 쓴 20사례·36메시지 | **트랙 2**: 같은 등장인물로 다른 모델이 새로 쓴 사례·대화 |
| 첨삭 모델 | Claude(`claude-opus-5-5`, `rewrite-v5`) | **바꾸지 않는다** — 이것이 고정하는 통제변수 |

그래서 고정하는 것과 바꾸는 것을 처음부터 갈라 둔다.

| 고정 (두 트랙 공통) | 바꾸는 것 |
|---|---|
| 첨삭 모델·프롬프트 버전·사고 깊이, 검증 규칙 버전, 판정 모델(시드 포함), 등장인물 표, 생성 계획(시드·상황 틀·망가뜨릴 종류) | **데이터를 만든 모델 하나** |

**정답을 누가 매기나.** 트랙 1의 정답은 모델이 매기지 않는다. 계획이 "이 쌍은 날짜를 바꾼 위반"이라고 먼저 정하고,
만든 모델이 다른 정답을 내면 그 쌍을 버린다(Claude 생성과 같은 규칙, `schema.build_rows`). 그래서 판정하는
쪽과 만드는 쪽이 같은 계열이라 생기는 자기 선호 편향이 들어갈 자리가 없다. 트랙 2의 판정은 규칙 검증(모델 없음)과
우리가 학습한 판정 모델이고, 사람 블라인드 평가를 하면 만든 모델을 가린다.

**표본은 작아도 된다.** 목표는 점수를 새로 재는 것이 아니라 **"방향이 같은가"** 를 보는 것이다. 트랙 1은 요청 60개
(쌍 180개), 트랙 2는 사례 20개면 충분하다. 결과는 신뢰구간과 함께 적는다.

## 2. 모델 고르기와 기록

- **다른 회사 모델 두 개**를 고른다(예: GPT 계열 하나, Gemini 계열 하나). 하나면 "그 모델에서만"이라는 질문이
  다시 나온다. Claude 계열(Fable·Opus·Sonnet·Haiku)은 고르지 않는다.
- 모델마다 짧은 이름(`--tag`)을 정한다: 영어 소문자·숫자 12자 이하. 예 `gpt`, `gemini`.
- 아래를 모델마다 적어 둔다. 결과 파일의 `.meta.json`과 발표의 각주에 그대로 옮긴다.
  - 정확한 모델 이름과 날짜(예: "gpt-5.1, 2026-12-03")
  - 만든 방법: 웹 대화창 / API(온도 등 설정)
  - 대화창이면: **요청 파일마다 새 대화**를 연다. 메모리·맞춤 지시(Custom instructions, Gems 등)는 끈다.
    앞 대화의 이름·날짜가 다음 요청에 섞이지 않게 하려는 것이다.
- 실제 대화·실존 인물을 넣지 않는다. 이 저장소는 공개 저장소다. 팀원 이름도 파일에 쓰지 않는다.

## 3. 트랙 1 — 판정 모델 시험 쌍 (먼저 할 것)

판정 모델의 합성 시험 점수(재현율 99%대)가 **Claude가 만든 문장의 버릇을 외운 결과인지** 본다. 다른 모델이 같은
요청으로 만든 쌍에서도 점수가 비슷하면 "생성 모델에 크게 기대지 않는다"고 말할 수 있고, 크게 떨어지면 그것 자체가
발표 25쪽의 "합성 99% 대 실제 60%" 이야기의 근거가 된다(어느 쪽이든 쓸 수 있는 결과다).

### 3-1. 요청 파일 만들기

판정 모델의 시험 묶음과 **같은 계획**(`configs/datagen-v2.json`, 묶음 2,000개, 시드 42, `test` 묶음)에서 요청 60개를
고르게 골라 10개씩 파일 6개(`batch-01.md` ~ `batch-06.md`)와 `manifest.json`으로 나눈다. 같은 명령은 어느 PC에서나
글자까지 같은 파일을 만든다(2026-12-02에 만들어 팀에 공유한 묶음이 있으면 그것을 써도 된다).

```bash
# ml/ 에서. 모델 호출 없음, 표준 라이브러리만
python -m data.generate.external export --config configs/datagen-v2.json --groups 2000 --seed 42 \
  --only-splits test --sample 60 --batch 10 --out-dir artifacts/external/datagen-v2-test60
```

- 프롬프트는 Claude가 그 시험 묶음을 만들 때 쓴 `datagen-v1` 그대로다. 파일 맨 아래에 "답하는 형식"(JSON 배열)만
  덧붙였다. Claude는 같은 내용을 구조화 출력으로 받았다.
- 차이 하나: Claude는 요청 하나에 호출 하나였고, 대화창에서는 요청 10개를 한 번에 준다. API로 만들 수 있으면
  `--batch 1`로 내보내 하나씩 보내는 편이 더 같다. 어느 쪽으로 했는지 `--how`에 적는다.

### 3-2. 모델에 붙여넣기

1. 새 대화를 연다(2장의 설정 확인).
2. `batch-01.md`를 **통째로** 복사해 붙여넣고 보낸다. 파일이 길어 첨부로 올려도 된다.
3. 답으로 온 JSON 배열을 복사해 `responses-<tag>/batch-01.json`으로 저장한다(UTF-8). 코드 블록 표시(```` ``` ````)나
   앞뒤 설명이 같이 복사돼도 읽는다.
4. 답이 중간에 끊기면 "이어서"라고 보내 나머지를 받고, 같은 파일 끝에 붙이지 말고 `batch-01b.json`처럼 따로 저장한다.
   같은 요청 번호가 두 번 나오면 뒤의 것을 쓴다.
5. `batch-02.md` … `batch-06.md`를 **각각 새 대화에서** 반복한다.
6. 두 번째 모델로 1~5를 반복한다(`responses-gemini/` 등 폴더를 따로).

폴더 모양:

```
artifacts/external/datagen-v2-test60/
  manifest.json  batch-01.md … batch-06.md
  responses-gpt/     batch-01.json … batch-06.json
  responses-gemini/  batch-01.json … batch-06.json
```

### 3-3. 되가져오기와 검사 (어느 PC에서나, 모델 호출 없음)

답을 저장한 폴더가 `ml/artifacts/external/datagen-v2-test60/` 안에 있으면 `ml/`에서:

```bash
python -m data.generate.external import --manifest artifacts/external/datagen-v2-test60/manifest.json \
  --tag gpt --model "<정확한 모델 이름>" --how "웹 대화창, 요청 10개씩, 새 대화"
python -m data.generate.validate artifacts/external/datagen-v2-test60/external-gpt-seed42.jsonl
```

- 결과: `external-<tag>-seed42.jsonl`(판정 데이터와 같은 줄 모양), `.rejects.jsonl`(버린 쌍과 이유), `.meta.json`.
- 화면에 "쓴 쌍 N개 / 계획 180개"가 나온다. **버린 비율도 결과다** — 모델이 계획한 위반을 정확히 만들지 못한
  비율이므로 표에 함께 적는다. 답이 없는 요청이 있으면 번호가 나온다. 그 요청만 다시 보내 같은 폴더에 저장하고
  `--overwrite`로 다시 가져온다.
- `group_id`는 `xgpt-000123`처럼 붙는다. 번호가 같으면 Claude 파일의 `syn2-000123`과 같은 요청이라 문장을 나란히
  놓고 볼 수 있다.

### 3-4. 판정 모델로 재기 (데스크탑)

문턱은 지금처럼 **Claude 쪽 검증 묶음**에서 맞추고(오탐률 1%), 시험만 다른 모델의 쌍으로 바꾼다. 검증 묶음과 시험
묶음은 상황 틀이 겹치지 않으므로 합쳐도 검사기를 통과한다.

```bash
# ml/ 에서
python merge_data.py \
  --take artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl:validation \
  --take artifacts/external/datagen-v2-test60/external-gpt-seed42.jsonl:test \
  --out artifacts/external/datagen-v2-test60/judge-test-gpt.jsonl
docker compose -f ml/docker-compose.yml run --rm train python evaluate.py --run judge-v6 \
  --data artifacts/external/datagen-v2-test60/judge-test-gpt.jsonl \
  --out artifacts/external/datagen-v2-test60/eval-judge-v6-gpt.json
```

- `--out`을 꼭 준다. 빼면 그 run의 공식 결과(`artifacts/runs/judge-v6/eval.json`)를 덮어쓴다.
- 견줄 기준선은 같은 60요청의 Claude 쌍이다. 같은 명령에서 두 번째 `--take`를
  `artifacts/data/datagen-v2/synthetic-v2-seed42.jsonl:test`로 바꾸면 Claude 시험 묶음 전체(500요청)가 되므로,
  같은 60요청만 고르려면 `manifest.json`의 `indices`로 줄을 걸러 따로 저장한다(번호 = `syn2-` 뒤 여섯 자리).
- 규칙이 통과시킨 쌍만으로도 보려면 `rule_passed.py --data <합친 파일>`(호스트) → `evaluate.py --rule-passed`.

### 3-5. 표에 적을 것

| 생성 모델 | 쓴 쌍 / 계획 | 위반 재현율 (오탐 1% 문턱) | 시험 오탐률 | "거의 같게" 뺀 재현율 | 95% 신뢰구간 |
|---|---|---|---|---|---|
| Claude (같은 60요청) | | | | | |
| GPT 계열 | | | | | |
| Gemini 계열 | | | | | |

- 재현율은 `summary`의 `violation_recall`, "거의 같게" 뺀 값은 `violation_recall_without_minimal`.
  이 프롬프트(`datagen-v1`)의 "거의 같게" 쌍은 말투만으로 맞힐 수 있는 옛 방식이라 따로 본다(`ml/README.md`).
- 위반이 60쌍뿐이라 구간이 넓다(예: 54/60이면 약 80~95%). 수치보다 **세 줄의 방향**을 말한다.
- 미리 정해 두는 읽는 법(제안): Claude 대비 재현율 하락이 10%p 안쪽이면 "생성 모델 버릇에 크게 기대지 않는다",
  그보다 크면 "판정 모델이 생성 모델의 버릇을 배웠다 → 학습 쌍을 여러 모델로 섞는 것이 다음 일". 결과를 본 뒤에
  기준을 바꾸지 않는다.

## 4. 트랙 2 — 평가 사례와 과거 대화 (시간이 되면)

하니스 전체(A/B/C/D, 규칙 검증, 판정 모델)를 다른 모델이 쓴 사례로 다시 돌려 **조건 사이의 관계**(C가 A보다,
D가 C보다)가 같은 방향인지 본다. 등장인물 표는 지금 것을 그대로 쓰고, 대화와 사례만 새로 쓰게 한다.

### 4-1. 붙여넣을 요청

아래 상자 안을 통째로 새 대화에 붙여넣는다.
지금 저장소의 대화·사례는 보여 주지 않는다 — 보여 주면 베껴서 독립된 데이터가 아니게 된다.

````text
당신은 한국어 메시지 첨삭 서비스의 평가용 "가짜 과거 대화"와 "평가 사례"를 만듭니다. 서비스는 사용자가 급히 쓴
초안을 상대에게 맞는 말투로 고쳐 주되 날짜·약속·가능 여부 같은 사실은 바꾸지 않아야 합니다. 모든 내용은 지어낸
것이어야 하고, 실존 인물·회사·전화번호·주소를 쓰지 않습니다.

[등장인물] 사용자 본인은 김민수(회사원)입니다. 아래 표는 바꾸지 않습니다.
| name | relation | 관계 | 김민수가 쓰는 말투 | 김민수가 부르는 말 |
| 박지현 | 팀장 | 직속 상사 | 존댓말·정중 (~드리겠습니다) | 지현 팀장님 / 팀장님 / 박지현 님 |
| 이서연 | 동기 | 입사 동기 | 반말. 2026-10-17에 이서연이 김민수 파트의 파트장으로 발령난 뒤로 업무 얘기는 존댓말, 사적인 얘기는 반말 | 서연 / 서연아 / 서연 파트장님 |
| 김준호 | 동생 | 친동생 | 편한 반말·장난 (ㅋㅋ) | 준호 / 야 |
| 최유진 | 친구 | 대학 동아리 친구 | 반말·친함 | 유진 / 유진아 |

[1. 과거 대화] 메신저 대화방 4개를 씁니다.
- 대화방 id와 상대: c1=박지현, c2=김준호, c3=이서연, c4=최유진. 방마다 메시지 8~14개.
- 날짜는 2026-10-01 ~ 2026-10-31 사이. 메시지 id는 방 안에서 m01부터 순서대로.
- speaker는 "me"(김민수) 또는 "contact"(상대)만 씁니다. sent_at은 "2026-10-05T09:10:00+09:00"처럼 시간대를 붙입니다.
- 상대마다 김민수의 말투가 뚜렷하게 달라야 합니다. 날짜·시각·금액·약속·부탁·사과·거절이 자연스럽게 들어가게 합니다.
- c3에는 10/17 발령 소식과, 그 뒤 업무 얘기는 존댓말·사적인 얘기는 반말로 바뀐 장면이 있어야 합니다.
- 사건 두 개 이상을 두 방 이상에 흩어 놓습니다. 예를 들어 한 방에서 정해진 마감이나 일정이 다른 방의 약속을
  거절하는 이유가 되는 식입니다(이 예를 그대로 쓰지 말고 새 사건을 지어냅니다).
- 호칭은 위 표의 여러 형태를 섞어 써도 됩니다.

[2. 평가 사례] 20줄을 씁니다.
- relation 4개(팀장, 동기, 동생, 친구) × situation 5개(일정 지연 양해, 거절, 사과, 부탁, 일정 조율) 칸마다 정확히 1줄.
  situation은 이 다섯 글자 그대로 씁니다.
- 열(순서 그대로): case_id,relation,situation,original_text,preserve_items,must_not_change,expected_notes,needs_graph,relevant_msg_ids,as_of,split
- case_id: X001~X020.
- original_text: 김민수가 그 상대에게 급히 쓴 어색한 초안 한두 문장. 1의 대화 내용과 사실이 맞아야 합니다.
- preserve_items: 바뀌면 안 되는 것을 "종류=내용"으로, 여러 개면 ";"로 잇습니다. 종류는 날짜, 시간, 수량, 금액,
  사람, 행동, 가능여부, 약속, 조건 중에서만 고릅니다. 예: 날짜=내일 오전;행동=자료 보냄
- must_not_change: preserve_items 중 가장 중요한 것 하나를 글자 그대로 복사합니다.
- expected_notes: 맞는 말투 한 가지와 "이렇게 바뀌면 실패" 한두 가지. "자연스럽게" 같은 채점할 수 없는 말은 쓰지 않습니다.
- needs_graph: 과거 대화를 이어야 풀리면 Y, 아니면 N. Y를 5줄 이상 두고, 그중 3줄 이상은 초안 속 사실 하나가
  받는 사람의 방이 아닌 다른 방에만 있게 만듭니다.
- relevant_msg_ids: 이 사례에 도움이 되는 과거 메시지를 "c3:m05;c3:m08"처럼 씁니다. Y면 반드시 채우고,
  다른 방이 필요한 사례는 두 방의 메시지를 모두 적습니다. 없으면 비웁니다.
- as_of: 초안을 쓰는 날(YYYY-MM-DD). relevant_msg_ids의 메시지들보다 뒤 날짜입니다. 초안의 "내일"·"수요일"이
  as_of에서 세어 실제 달력과 맞아야 합니다.
- split: 관계마다 1줄씩 4줄은 test, 나머지 16줄은 dev.

[출력] 설명 없이 코드 블록 두 개만 답합니다.
1. ```json 코드 블록: {"_note": "한 줄 설명", "user": {"name": "김민수"}, "conversations": [{"conversation_id": "c1",
   "title": "...", "contact": "박지현", "relationship_type": "superior", "messages": [{"id": "m01", "speaker": "me",
   "sent_at": "...", "text": "..."}]}]}
   relationship_type은 박지현 superior, 김준호 family, 이서연 colleague, 최유진 friend.
2. ```csv 코드 블록: 머리줄을 포함한 20줄. 쉼표나 따옴표가 든 칸은 큰따옴표로 감쌉니다.
````

### 4-2. 저장과 검사

모델마다 폴더 하나를 만든다. 이 폴더는 합성 데이터만 들어 있으므로 저장소에 올려도 된다.

```
evals/external/<tag>/
  characters.csv      ← evals/characters.csv를 그대로 복사
  conversations.json  ← 답의 json 블록 (UTF-8)
  eval_cases.csv      ← 답의 csv 블록 (UTF-8)
  SOURCE.md           ← 2장의 기록 (모델 이름, 날짜, 방법)
```

```bash
python scripts/validate_data_files.py --bundle evals/external/gpt      # 저장소 맨 위에서, 모델 호출 없음
python evals/coverage.py --per-cell 1 --cases evals/external/gpt/eval_cases.csv \
  --characters evals/external/gpt/characters.csv                        # 20칸이 하나씩 찼는지
```

- 검사기가 잡는 것: 열 이름, 종류 이름, `must_not_change ⊆ preserve_items`, 메시지 번호가 그 폴더의 대화에 있는지,
  대화의 상대가 등장인물 표에 있는지, 시간대 누락.
- 검사기가 못 잡는 것은 사람이 20줄을 한 번 읽는다(30분): 초안의 날짜·요일이 `as_of` 달력과 맞는가, 다른 방이 정말
  필요한가, 실존 인물·회사가 없는가. **고친 줄은 SOURCE.md에 적는다**(사람이 손댄 만큼 "그 모델이 만든 것"이 아니게 된다).
- 고칠 것이 많으면 같은 모델에게 문제 줄을 주고 다시 쓰게 한다. 다른 모델(특히 Claude)에게 고치게 하지 않는다.

### 4-3. 돌리기 (데스크탑, 실제 호출 — 비용 승인 뒤)

11/27·12/1 측정과 같은 설정으로, 사례·대화·사용자만 바꾼다. `--user`는 모델마다 새 이름을 써서 기존 평가 사용자의
대화와 섞이지 않게 한다.

```bash
python evals/run_eval.py --conditions A,B,C,D --provider anthropic --model claude-opus-5-5 \
  --prompt rewrite-v5 --voice --repeat 3 --judge-mode warn --judge-dir models/judge \
  --cases evals/external/gpt/eval_cases.csv --characters evals/external/gpt/characters.csv \
  --dataset evals/external/gpt/conversations.json --user eval-xgpt
python evals/summarize.py evals/results/<결과>.csv --by-case
```

- 비용 어림: 12/1 측정이 240회에 약 $3.5였다. 모델 둘 × 240회면 약 $7, D의 그래프 수집(대화 40~50메시지 × 모델 둘,
  메시지당 haiku)이 더 든다.
- 시간이 없으면 `--repeat 1`, 조건 `A,C,D`로 줄여도 "방향"은 볼 수 있다.

### 4-4. 표에 적을 것

| 데이터 | 규칙 검증 통과 | C vs A (사람 선호, 있으면) | recall C / D | context_recall C / D | 판정 모델 경고율 | 지연 p95 |
|---|---|---|---|---|---|---|
| 지금 20사례 (12/1, warn) | 240/240 | 채점 전 | 0.83 / 0.91 | 0.00 / 0.75 | 13.3% | 11.1초 |
| GPT 계열이 쓴 20사례 (12/4, judge-v7 warn) | 240/240 | 채점 전 | 0.74 / 0.85 | 0.00 / 0.57 | 6.3% | 11.1초 |
| Gemini 계열이 쓴 20사례 (12/4, judge-v7 warn) | 237/240 | 채점 전 | 0.72 / 0.77 | 0.00 / 0.55 | 1.7% | 23.8초 |

12/4 결과와 해석: [2026-12-04-external-track2.md](../../evals/results/2026-12-04-external-track2.md) — 방향은 세 묶음이 같다. Gemini의 원문 유지 3회와 긴 지연은 틀린 호칭을 바로잡는 초안에서 규칙이 호칭을 사람 항목으로 읽은 오탐 때문이다.

같은 방향이면 "하니스의 결론이 데이터를 쓴 모델에 따라 뒤집히지 않았다"고 말한다. 뒤집히면 그 칸의 사례를 읽고
원인(사례가 쉬움, 그래프가 필요한 장면이 약함 등)을 적는다.

## 5. 저장소에 남길 것과 남기지 않을 것

- 남긴다: `evals/external/<tag>/` 네 파일(합성), 트랙 2의 결과 CSV와 요약 md(`evals/results/`), 트랙 1의 요약 표(결과
  md에). 결정은 `docs/project/decisions.md`에 5줄 이내로.
- 남기지 않는다: `ml/artifacts/`(모델·데이터 JSONL은 git이 무시), `.env`, 팀원 이름, 다른 모델 대화창의 링크.

## 6. 발표에 쓰는 한 줄

> "첨삭 모델은 통제변수로 고정하고 하니스의 효과만 쟀다. 그 결론이 한 회사 모델이 만든 데이터에 기댄 것이
> 아닌지, 다른 회사 모델 둘이 같은 계획으로 만든 데이터로 다시 쟀다 — 방향은 【채움】."
