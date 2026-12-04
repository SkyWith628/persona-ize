"""0단계 시트를 여러 사람이 나눠 읽게 쪼갠다. 모델 호출 없음.

    python ml/step0/split_sheet.py                 # 3명, 함께 읽는 쌍 30개
    python ml/step0/split_sheet.py --reviewers 2 --shared 20
    python ml/step0/split_sheet.py --sheet ml/step0/sheets/step0_sheet_new40.csv --limit 100 --shared 25 \
        --out-dir ml/step0/sheets/new40      # 580쌍에서 100쌍만 골라 셋에게 (함께 읽는 25쌍 + 25쌍씩)

`sheets/step0_sheet_main.csv`의 쌍을 사람 수만큼 나눠 `sheets/step0_sheet_r1.csv`, `r2`, … 를 쓴다.

- 함께 읽는 쌍(`--shared`)은 모든 시트에 들어간다. 사람마다 판정이 얼마나 같은지 재는 데 쓴다.
  나머지는 한 사람만 읽는다.
- 어느 쌍이 함께 읽는 쌍인지는 시트에 적지 않고, 시트마다 줄 순서를 따로 섞는다(서로 맞춰 보지 않게).
- `--limit N`: 전체에서 N쌍만 무작위로(고정 시드) 골라 나눈다. 함께 읽는 쌍도 N 안에서 고른다.
- 고정 시드라 다시 돌려도 같은 시트가 나온다. 이미 적은 칸이 있는 시트는 덮어쓰지 않는다(`--force`).
- 집계는 그대로 `python ml/step0/tally.py` — 나눈 시트가 있으면 그것들을 읽고, 여럿이 읽은 쌍은
  라벨마다 많은 쪽을 따른다(갈리면 판정 보류).
"""

from __future__ import annotations

import argparse
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from make_sheet import MAIN_SHEET, SEED, SHEET_COLUMNS, SHEETS_DIR, has_answers, read_csv, write_csv  # noqa: E402

REVIEWER_SHEET = "step0_sheet_r{n}.csv"
REVIEWER_GLOB = "step0_sheet_r[0-9]*.csv"


def split(
    rows: list[dict[str, str]], reviewers: int, shared: int, seed: int = SEED, limit: int | None = None
) -> list[list[dict[str, str]]]:
    """사람마다 읽을 줄. 함께 읽는 `shared`개는 모두에게, 나머지는 돌아가며 한 사람에게.

    `limit`: 섞은 뒤 앞의 N쌍만 쓴다(나머지는 아무에게도 가지 않는다).
    """
    if reviewers < 1:
        raise ValueError("읽는 사람은 1명 이상입니다")
    order = sorted(rows, key=lambda row: row["item_id"])  # 입력 순서와 상관없이 같은 결과
    random.Random(seed).shuffle(order)
    if limit is not None:
        if limit < 1:
            raise ValueError("--limit은 1 이상입니다")
        order = order[:limit]
    if not 0 <= shared <= len(order):
        raise ValueError(f"함께 읽는 쌍은 0개 이상 {len(order)}개 이하입니다")
    common, rest = order[:shared], order[shared:]
    sheets = [list(common) for _ in range(reviewers)]
    for index, row in enumerate(rest):
        sheets[index % reviewers].append(row)
    for number, sheet in enumerate(sheets, start=1):
        random.Random(seed + number).shuffle(sheet)
    return sheets


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="0단계 시트를 여러 사람용으로 나눈다 (모델 호출 없음)")
    parser.add_argument("--sheet", type=Path, default=SHEETS_DIR / MAIN_SHEET)
    parser.add_argument("--out-dir", type=Path, default=SHEETS_DIR)
    parser.add_argument("--reviewers", type=int, default=3)
    parser.add_argument("--shared", type=int, default=30, help="모두가 함께 읽는 쌍의 수")
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--limit", type=int, default=None, help="전체에서 이만큼만 골라 나눈다")
    parser.add_argument("--force", action="store_true", help="사람이 적은 칸이 있는 시트도 덮어쓴다")
    args = parser.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    rows = read_csv(args.sheet)
    if has_answers(args.sheet):
        print(f"{args.sheet.name}에 이미 적은 칸이 있습니다. 채점한 시트는 나누지 않습니다.", file=sys.stderr)
        return 1
    try:
        sheets = split(rows, args.reviewers, args.shared, seed=args.seed, limit=args.limit)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    targets = [args.out_dir / REVIEWER_SHEET.format(n=n) for n in range(1, args.reviewers + 1)]
    filled = [p for p in targets if has_answers(p)]
    if filled and not args.force:
        names = ", ".join(p.name for p in filled)
        print(f"이미 적은 칸이 있어 덮어쓰지 않았습니다: {names} (그래도 쓰려면 --force)", file=sys.stderr)
        return 1
    for path, sheet in zip(targets, sheets, strict=True):
        write_csv(path, SHEET_COLUMNS, sheet)
        print(f"{path.name}: {len(sheet)}쌍")
    used = len({row["item_id"] for sheet in sheets for row in sheet})
    print(f"전체 {len(rows)}쌍 중 {used}쌍 · 함께 읽는 쌍 {args.shared}개 · 쓴 곳: {args.out_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
