# ml/data

## 무엇을 어디에

| 자리 | 무엇 | git |
| --- | --- | --- |
| `raw/<데이터셋 이름>/` | 내려받은 공개 데이터셋 원본 | 무시 |
| `ml/data/` 바로 아래 | 데이터를 받거나 만드는 스크립트, 합성 시험 묶음 | 커밋 |

- 공개 데이터셋은 하나에 폴더 하나입니다. 폴더 이름은 소문자와 `-`·`_`만 씁니다(예: `raw/klue-nli/`).
  코드에서는 `common.raw_dataset_dir("klue-nli")`가 폴더를 만들어 경로를 돌려줍니다.
- 받은 폴더마다 `SOURCE.md`를 함께 둡니다: 출처 주소, 라이선스, 받은 날짜, 판(리비전), 받은 명령.
  `raw/`는 git이 무시하므로 이 파일도 커밋되지 않습니다. 커밋해서 남길 내용(무엇을 왜 받았는지,
  라이선스)은 이 README 아래에 표로 적습니다.
- 가공한 결과(합친 것, 나눈 것, 토큰으로 바꾼 것)는 `raw/`가 아니라 `ml/artifacts/`에 둡니다.
  스크립트로 다시 만들 수 있는 것은 커밋하지 않습니다.
- **실제 대화는 여기에도, `raw/`에도 두지 않습니다.** 저장소에 넣는 것은 합성 데이터뿐입니다.
- Hugging Face `datasets`로 읽기만 하는 것은 볼륨의 캐시(`/cache/huggingface`)에 남으니
  `raw/`로 옮길 필요가 없습니다. `raw/`는 파일로 받아 두어야 하는 것의 자리입니다.

## 받은 데이터셋

`download_public.py`가 받습니다. 저장소 맨 위에서 칩니다. 이미 다 받은 것은 건너뛰고, 받은 뒤에는
행 수·빈 글·라벨 분포·글자 수를 찍어 점검합니다.

```bash
docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py            # 전부
docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py klue       # 고른 것만
docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py --force    # 다시 받기
docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py --verify-only
```

파일은 `raw/<이름>/<config>-<split>.parquet`입니다(SmileStyle은 `smilestyle_dataset.tsv`). 폴더마다
`SOURCE.md`(출처·라이선스·판·행 수·열)와 `manifest.json`(다 받았는지 판단하는 근거)이 함께 생깁니다.
Hugging Face 것은 허브가 자동으로 바꿔 둔 parquet(`refs/convert/parquet`)을 받습니다. `kor_nli`가
로딩 스크립트 방식이라 `load_dataset`으로는 읽히지 않기 때문에 네 개를 같은 길로 받습니다.

2026-11-27에 받은 것 (합계 약 89MB):

| 이름 (`raw/` 아래) | 출처 | 행 | 라이선스 | 쓰임 |
| --- | --- | --- | --- | --- |
| `klue` (nli) | HF [`klue/klue`](https://huggingface.co/datasets/klue/klue) | train 24,998 / validation 3,000 | CC BY-SA 4.0 | 중간 과제 학습 |
| `klue` (sts) | 위와 같음 | train 11,668 / validation 519 | CC BY-SA 4.0 | 정상/위반 쌍의 보조 재료 |
| `kor_nli` | HF [`kakaobrain/kor_nli`](https://huggingface.co/datasets/kakaobrain/kor_nli) | multi_nli 392,702 / snli 550,152 / xnli validation 2,490 · test 5,010 | CC BY-SA 4.0 | 중간 과제 학습 |
| `paws_x_ko` | HF [`google-research-datasets/paws-x`](https://huggingface.co/datasets/google-research-datasets/paws-x) (ko) | train 49,401 / validation 2,000 / test 2,000 | 허브 표기 "other" | 정상/위반 쌍의 보조 재료 (낱말은 거의 같고 뜻이 다른 쌍) |
| `kobest_sentineg` | HF [`skt/kobest_v1`](https://huggingface.co/datasets/skt/kobest_v1) (sentineg) | train 3,649 / validation 400 / test 397 / test_originated 397 | CC BY-SA 4.0 | 정상/위반 쌍의 보조 재료 (부정 표현) |
| `smilestyle` | GitHub [`smilegate-ai/korean_smile_style_dataset`](https://github.com/smilegate-ai/korean_smile_style_dataset) | 3,705 (내용이 있는 행 3,470), 말투 17개 | CC BY-NC 4.0 | 정상/위반 쌍의 보조 재료 (같은 뜻, 다른 말투) |

라이선스와 품질에서 조심할 것:

- **SmileStyle은 비상업(CC BY-NC 4.0)입니다.** 이 데이터가 섞인 학습 데이터나 모델은 상업적으로 쓰지 않습니다.
  저장소 README가 스스로 장난감 데이터셋이고 오타가 있다고 밝힙니다. 235행은 전부 빈 행이고(대화 사이의 구분으로 보입니다),
  `formal`·`informal`·`chat`·`choding`·`joongding` 다섯 말투만 3,470행 모두 채워져 있습니다. 나머지는 1,000~1,800행입니다.
- **PAWS-X는 허브의 라이선스 표기가 "other"입니다.** 쓰기 전에 데이터 카드의 조건을 확인합니다.
  train은 기계 번역이고, **272행은 두 문장이 모두 빈 글**입니다(라벨은 붙어 있습니다). 쓸 때 걸러야 합니다.
  글이 완전히 같은 행도 train에 1,472개 있습니다.
- **CC BY-SA 4.0 세 가지(KLUE, KorNLI, KoBEST)** 는 출처를 밝히고, 고쳐서 배포하면 같은 조건으로 내야 합니다.
- **KorNLI의 multi_nli·snli는 기계 번역**이라 번역투와 오역이 섞여 있습니다(xnli만 사람이 번역). 글이 같은 행이
  multi_nli에 311개, snli에 1,279개 있습니다. multi_nli의 premise는 길게는 853자까지 갑니다(99%는 174자 이하).
- KLUE-STS의 라벨은 묶음 열 `labels`(`label` 0~5점, `real-label`, `binary-label`)입니다.
  KoBEST sentineg의 `label`은 이름 없는 0/1입니다(견본으로 보면 0 = 부정, 1 = 긍정).

글자 수(50% / 95% / 99%, 최대 길이를 정할 때 참고):

| 데이터 | 첫 문장 | 둘째 문장 |
| --- | --- | --- |
| klue nli | 43 / 82 / 88 | 23 / 43 / 57 |
| klue sts | 29 / 74 / 92 | 28 / 71 / 90 |
| kor_nli multi_nli | 48 / 119 / 174 | 27 / 50 / 67 |
| kor_nli snli | 30 / 60 / 80 | 18 / 35 / 46 |
| kor_nli xnli | 51 / 95 / 109 | 25 / 46 / 57 |
| paws_x_ko | 67 / 113 / 135 | 67 / 113 / 135 |
| kobest_sentineg | 17 / 33 / 39 | (한 문장) |
| smilestyle | formal 25 / 49 / 67 | informal 23 / 47 / 65 |
