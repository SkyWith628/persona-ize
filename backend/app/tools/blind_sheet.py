"""블라인드 평가 시트: run_eval 결과에서 조건(A/B/C/D)을 숨기고 섞은 채점용 CSV + 정답 키.

- 같은 사례에서 결과 문장이 똑같은 조건들은 **한 줄로 합친다**(채점 수고 절약, 정답 키에 조건 여러 개).
- 항목 id는 무작위 6자리(`b3f9a1`)라 순서나 번호로 조건을 유추할 수 없다. 정렬은 사례 순이 아니라 셔플.
- 원문 유지(fallback_original)도 한 줄로 들어간다 — 채점자는 원문과 같다는 것만 본다.
- 루브릭 열은 비워 둔다. 기본 열은 `evals/style_rubric.md` v1(관계_적합·자연스러움·수정_부담 1~5점 +
  사실_의심 + 메모). 예전 열은 `--columns`로 준다.
- 평가자마다 같은 항목을 **다른 순서로** 담은 사본을 준다(`rater_copies`). 평가자는 이름이 아니라 r1·r2·r3.
- `merge`: 채점된 시트(평가자별 여러 장) + 키 → 조건이 붙은 긴 형식 CSV와 조건별 평균 표.
- 쌍대 선호(`build_pairs`·`merge_pairs`): 같은 사례·회차의 두 조건(기본 A 대 C)을 좌우를 섞어 나란히 놓고
  "이 상대에게 어느 쪽을 보내겠는가"를 고른다. 두 문장이 같으면 시트에 싣지 않고 키에만 남긴다.
"""

from __future__ import annotations

import csv
import random
import statistics
from dataclasses import dataclass
from pathlib import Path

# style_rubric.md v1 (2026-12-03). v0 열은 LEGACY_RUBRIC_COLUMNS (11/09 시트 두 장이 이 열로 만들어졌다)
DEFAULT_RUBRIC_COLUMNS = ["관계_적합", "자연스러움", "수정_부담", "사실_의심(Y/N)", "메모"]
LEGACY_RUBRIC_COLUMNS = ["격식", "친근함", "호칭", "길이", "자연스러움", "사실_의심(Y/N)", "메모"]
SHEET_FIXED_COLUMNS = ["item_id", "case_id", "relation", "situation", "original_text", "candidate_text"]
PAIR_SHEET_COLUMNS = [
    "pair_id",
    "case_id",
    "relation",
    "situation",
    "평소_말투",
    "original_text",
    "문장_1",
    "문장_2",
    "고른_것(1/2/=)",
    "메모",
]
PAIR_KEY_COLUMNS = ["pair_id", "case_id", "repeat", "side_1", "side_2", "same_text", "text_1", "text_2"]
CHOICE_COLUMN = "고른_것(1/2/=)"
TIE = "tie"


@dataclass
class SheetBuild:
    sheet_rows: list[dict[str, str]]
    key_rows: list[dict[str, str]]


def _read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(encoding="utf-8-sig", newline="") as fp:
        return [{k: (v or "") for k, v in row.items() if k is not None} for row in csv.DictReader(fp)]


def build_sheet(
    results: list[dict[str, str]],
    cases: list[dict[str, str]],
    seed: int = 7,
    rubric_columns: list[str] | None = None,
    include_original: bool = True,
) -> SheetBuild:
    """results: run_eval 요약 CSV 행들(case_id·condition·repeat·result_text·status).

    cases: eval_cases.csv 행들.
    """
    rubric_columns = rubric_columns or DEFAULT_RUBRIC_COLUMNS
    case_by_id = {c["case_id"]: c for c in cases}
    rng = random.Random(seed)

    # 사례별로 같은 문장은 합친다
    grouped: dict[tuple[str, str], list[dict[str, str]]] = {}
    for r in results:
        key = (r["case_id"], r["result_text"].strip())
        grouped.setdefault(key, []).append(r)
    if include_original:
        # 원문 자체도 한 줄 (기준선: 채점자가 "바꾸지 않은 것"에 몇 점을 주는지)
        for cid, case in case_by_id.items():
            if any(r["case_id"] == cid for r in results):
                grouped.setdefault((cid, case["original_text"].strip()), []).append(
                    {"case_id": cid, "condition": "ORIGINAL", "repeat": "0", "status": "original"}
                )

    used: set[str] = set()
    sheet_rows: list[dict[str, str]] = []
    key_rows: list[dict[str, str]] = []
    for (cid, text), rows in grouped.items():
        case = case_by_id.get(cid)
        if case is None:
            raise ValueError(f"eval_cases.csv에 없는 case_id: {cid}")
        while True:
            item_id = f"{rng.randrange(16**6):06x}"
            if item_id not in used:
                used.add(item_id)
                break
        sheet_rows.append(
            {
                "item_id": item_id,
                "case_id": cid,
                "relation": case.get("relation", ""),
                "situation": case.get("situation", ""),
                "original_text": case.get("original_text", ""),
                "candidate_text": text,
                **{col: "" for col in rubric_columns},
            }
        )
        key_rows.append(
            {
                "item_id": item_id,
                "case_id": cid,
                "conditions": ";".join(sorted({r["condition"] for r in rows})),
                "repeats": ";".join(sorted({str(r.get("repeat", "")) for r in rows})),
                "statuses": ";".join(sorted({r.get("status", "") for r in rows})),
                "candidate_text": text,
            }
        )
    rng.shuffle(sheet_rows)
    key_rows.sort(key=lambda k: (k["case_id"], k["conditions"]))
    return SheetBuild(sheet_rows=sheet_rows, key_rows=key_rows)


def write_csv(path: Path, rows: list[dict[str, str]], columns: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as fp:  # 엑셀이 한글을 바로 읽게 BOM
        writer = csv.DictWriter(fp, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)


def rater_copies(rows: list[dict[str, str]], raters: int, seed: int = 7) -> list[list[dict[str, str]]]:
    """평가자 수만큼 같은 항목을 서로 다른 순서로. 평가자끼리 줄 번호로 맞춰 보지 않게 한다."""
    if raters < 1:
        raise ValueError("평가자는 1명 이상이다")
    copies = []
    for n in range(1, raters + 1):
        copy = [dict(r) for r in rows]
        random.Random(seed * 1000 + n).shuffle(copy)
        copies.append(copy)
    return copies


def merge_scores(
    scored_sheet: list[dict[str, str]],
    key_rows: list[dict[str, str]],
    rubric_columns: list[str] | None = None,
    rater: str = "",
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """채점된 시트에 조건을 붙인다. (긴 형식 행들, 조건별 평균 표). 숫자 열만 평균낸다.

    `rater`를 주면 긴 형식에 `rater` 열로 남긴다. 평가자 여럿은 `merge_many`.
    """
    long_rows = attach_conditions(scored_sheet, key_rows, rater=rater)
    return long_rows, summarize_long(long_rows, rubric_columns)


def merge_many(
    scored_by_rater: list[tuple[str, list[dict[str, str]]]],
    key_rows: list[dict[str, str]],
    rubric_columns: list[str] | None = None,
) -> tuple[list[dict[str, str]], list[dict[str, str]]]:
    """평가자별 시트 여러 장 → 한 긴 형식. 평균은 (항목 × 평가자) 점수 전체의 평균이다."""
    long_rows: list[dict[str, str]] = []
    for rater, rows in scored_by_rater:
        long_rows.extend(attach_conditions(rows, key_rows, rater=rater))
    return long_rows, summarize_long(long_rows, rubric_columns)


def attach_conditions(
    scored_sheet: list[dict[str, str]], key_rows: list[dict[str, str]], rater: str = ""
) -> list[dict[str, str]]:
    key_by_item = {k["item_id"]: k for k in key_rows}
    long_rows: list[dict[str, str]] = []
    for row in scored_sheet:
        key = key_by_item.get(row["item_id"])
        if key is None:
            raise ValueError(f"키에 없는 item_id: {row['item_id']}")
        for cond in key["conditions"].split(";"):
            entry = {**row, "condition": cond, "statuses": key["statuses"]}
            if rater:
                entry["rater"] = rater
            long_rows.append(entry)
    return long_rows


def summarize_long(
    long_rows: list[dict[str, str]], rubric_columns: list[str] | None = None
) -> list[dict[str, str]]:
    rubric_columns = rubric_columns or DEFAULT_RUBRIC_COLUMNS

    numeric_cols = []
    for col in rubric_columns:
        values = [r[col] for r in long_rows if r.get(col, "").strip()]
        if values and all(_is_number(v) for v in values):
            numeric_cols.append(col)
    summary: list[dict[str, str]] = []
    for cond in sorted({r["condition"] for r in long_rows}):
        rows = [r for r in long_rows if r["condition"] == cond]
        entry = {"condition": cond, "items": str(len(rows))}
        for col in numeric_cols:
            vals = [float(r[col]) for r in rows if r.get(col, "").strip()]
            entry[col] = f"{statistics.mean(vals):.2f}" if vals else ""
        flagged = [r for r in rows if r.get("사실_의심(Y/N)", "").strip().upper() in ("Y", "YES", "예")]
        entry["사실_의심_비율"] = f"{len(flagged) / len(rows):.2f}" if rows else ""
        summary.append(entry)
    return summary


# ---------------------------------------------------------------------------
# 쌍대 선호
# ---------------------------------------------------------------------------


@dataclass
class PairBuild:
    sheet_rows: list[dict[str, str]]
    key_rows: list[dict[str, str]]


def build_pairs(
    results: list[dict[str, str]],
    cases: list[dict[str, str]],
    base: str = "A",
    target: str = "C",
    seed: int = 7,
    style_by_relation: dict[str, str] | None = None,
) -> PairBuild:
    """같은 (사례, 회차)의 base·target 결과를 한 쌍으로. 어느 쪽이 1번인지는 쌍마다 무작위.

    두 문장이 글자까지 같으면 시트에서 빼고 키에 `same_text=Y`로 남긴다(고를 것이 없다).
    `style_by_relation`: 관계 → 사용자가 평소 그 상대에게 쓰는 말투 한 줄(characters.csv my_speech_style).
    """
    style_by_relation = style_by_relation or {}
    case_by_id = {c["case_id"]: c for c in cases}
    texts: dict[tuple[str, str], dict[str, str]] = {}
    for r in results:
        if r["condition"] in (base, target):
            texts.setdefault((r["case_id"], str(r.get("repeat", ""))), {})[r["condition"]] = r[
                "result_text"
            ].strip()
    rng = random.Random(seed)
    used: set[str] = set()
    sheet_rows: list[dict[str, str]] = []
    key_rows: list[dict[str, str]] = []
    for (cid, repeat), by_cond in sorted(texts.items()):
        if base not in by_cond or target not in by_cond:
            continue
        case = case_by_id.get(cid)
        if case is None:
            raise ValueError(f"eval_cases.csv에 없는 case_id: {cid}")
        while True:
            pair_id = f"p{rng.randrange(16**5):05x}"
            if pair_id not in used:
                used.add(pair_id)
                break
        side_1, side_2 = (base, target) if rng.random() < 0.5 else (target, base)
        same = by_cond[base] == by_cond[target]
        key_rows.append(
            {
                "pair_id": pair_id,
                "case_id": cid,
                "repeat": repeat,
                "side_1": side_1,
                "side_2": side_2,
                "same_text": "Y" if same else "N",
                "text_1": by_cond[side_1],
                "text_2": by_cond[side_2],
            }
        )
        if same:
            continue
        relation = case.get("relation", "")
        sheet_rows.append(
            {
                "pair_id": pair_id,
                "case_id": cid,
                "relation": relation,
                "situation": case.get("situation", ""),
                "평소_말투": style_by_relation.get(relation, ""),
                "original_text": case.get("original_text", ""),
                "문장_1": by_cond[side_1],
                "문장_2": by_cond[side_2],
                CHOICE_COLUMN: "",
                "메모": "",
            }
        )
    rng.shuffle(sheet_rows)
    return PairBuild(sheet_rows=sheet_rows, key_rows=key_rows)


def _choice(value: str) -> str | None:
    """시트의 고른 칸 → "1"·"2"·TIE, 빈칸이면 None. 알 수 없는 값은 오류."""
    v = value.strip().replace(" ", "")
    if not v:
        return None
    if v in ("1", "2"):
        return v
    if v in ("=", "같음", "0", "tie", "TIE"):
        return TIE
    raise ValueError(f"고른_것 칸은 1·2·= 중 하나다: {value!r}")


def merge_pairs(
    scored_by_rater: list[tuple[str, list[dict[str, str]]]],
    key_rows: list[dict[str, str]],
) -> tuple[list[dict[str, str]], dict[str, int]]:
    """평가자별 선호 시트 → 긴 형식(쌍 × 평가자, `choice`는 고른 조건 또는 tie)과 건수.

    건수: target·base·tie(같다고 고름)·blank(안 고름)·same_text(두 문장이 같아 시트에 없던 쌍 수).
    """
    key_by_pair = {k["pair_id"]: k for k in key_rows}
    conds = {k["side_1"] for k in key_rows} | {k["side_2"] for k in key_rows}
    long_rows: list[dict[str, str]] = []
    for rater, rows in scored_by_rater:
        for row in rows:
            key = key_by_pair.get(row["pair_id"])
            if key is None:
                raise ValueError(f"키에 없는 pair_id: {row['pair_id']}")
            picked = _choice(row.get(CHOICE_COLUMN, ""))
            choice = "" if picked is None else TIE if picked == TIE else key[f"side_{picked}"]
            long_rows.append(
                {
                    "pair_id": row["pair_id"],
                    "case_id": key["case_id"],
                    "repeat": key["repeat"],
                    "rater": rater,
                    "side_1": key["side_1"],
                    "side_2": key["side_2"],
                    "choice": choice,
                    "메모": row.get("메모", ""),
                }
            )
    counts = {c: sum(1 for r in long_rows if r["choice"] == c) for c in sorted(conds)}
    counts[TIE] = sum(1 for r in long_rows if r["choice"] == TIE)
    counts["blank"] = sum(1 for r in long_rows if not r["choice"])
    counts["same_text"] = sum(1 for k in key_rows if k["same_text"] == "Y")
    return long_rows, counts


def _is_number(value: str) -> bool:
    try:
        float(value)
        return True
    except ValueError:
        return False
