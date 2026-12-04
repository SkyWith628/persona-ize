"""블라인드 평가 시트 만들기 / 채점 결과 합치기. 모델 호출 없음. 진행 순서는 evals/style_rubric.md.

점수 시트 (루브릭 v1, 1~5점):
    python scripts/make_blind_sheet.py build evals/results/<결과>.csv --repeats 1 --raters 3 --name <이름>
      → evals/blind/<이름>-sheet-r1.csv … (평가자마다 순서만 다른 사본), evals/blind/<이름>-key.csv (git 제외)
    python scripts/make_blind_sheet.py merge evals/blind/<이름>-sheet-r1.csv <…-r2.csv> <…-r3.csv>
      → <이름>-merged.csv (조건·평가자 붙은 긴 형식 — summarize.py·report.py의 --scores), <이름>-summary.csv
      키는 시트 이름에서 찾는다(<이름>-key.csv). 다른 곳이면 --key. 예전 꼴 `merge 시트.csv 키.csv`도 된다.

쌍대 선호 (C 대 A):
    python scripts/make_blind_sheet.py pairs evals/results/<결과>.csv --raters 3 --name <이름>
      → evals/blind/<이름>-pairs-r1.csv …, evals/blind/<이름>-pairs-key.csv (git 제외)
    python scripts/make_blind_sheet.py merge-pairs evals/blind/<이름>-pairs-r1.csv <…r2> <…r3>
      → <이름>-pairs-merged.csv (summarize.py·report.py의 --preference)

평가자는 이름이 아니라 파일 끝의 r1·r2·r3으로 남는다(저장소가 공개라 이름을 적지 않는다).
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.tools.blind_sheet import (  # noqa: E402
    DEFAULT_RUBRIC_COLUMNS,
    PAIR_KEY_COLUMNS,
    PAIR_SHEET_COLUMNS,
    SHEET_FIXED_COLUMNS,
    TIE,
    _read_csv,
    build_pairs,
    build_sheet,
    merge_many,
    merge_pairs,
    rater_copies,
    write_csv,
)

BLIND_DIR = ROOT / "evals" / "blind"
KEY_COLUMNS = ["item_id", "case_id", "conditions", "repeats", "statuses", "candidate_text"]
_RATER = re.compile(r"-r(\d+)$")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="블라인드 평가 시트")
    sub = p.add_subparsers(dest="command", required=True)

    b = sub.add_parser("build", help="결과 CSV → 점수 시트 + 키")
    b.add_argument("results", type=Path, help="run_eval 요약 CSV")
    b.add_argument("--cases", type=Path, default=ROOT / "evals" / "eval_cases.csv")
    b.add_argument("--name", default=None, help="출력 이름 (기본: 결과 파일 이름)")
    b.add_argument("--seed", type=int, default=7)
    b.add_argument("--columns", default=",".join(DEFAULT_RUBRIC_COLUMNS), help="루브릭 열, 쉼표 구분")
    b.add_argument("--no-original", action="store_true", help="원문 기준선 줄을 넣지 않는다")
    b.add_argument("--repeats", default="", help="이 회차만 (쉼표 구분, 기본: 전부)")
    b.add_argument("--conditions", default="", help="이 조건만 (쉼표 구분, 기본: 전부)")
    b.add_argument("--raters", type=int, default=0, help="평가자 수만큼 -rN 사본 (0이면 한 장)")
    b.add_argument("--out-dir", type=Path, default=BLIND_DIR)

    m = sub.add_parser("merge", help="채점된 점수 시트(평가자별 여러 장) + 키 → 조건별 표")
    m.add_argument("scored", type=Path, nargs="+", help="채점된 시트들 (-r1, -r2 …)")
    m.add_argument("--key", type=Path, default=None, help="키 (기본: 시트 이름에서 찾는다)")
    m.add_argument("--columns", default=",".join(DEFAULT_RUBRIC_COLUMNS))
    m.add_argument("--name", default=None, help="출력 이름 (기본: 시트 이름)")

    q = sub.add_parser("pairs", help="결과 CSV → 쌍대 선호 시트 + 키")
    q.add_argument("results", type=Path)
    q.add_argument("--cases", type=Path, default=ROOT / "evals" / "eval_cases.csv")
    q.add_argument("--characters", type=Path, default=ROOT / "evals" / "characters.csv")
    q.add_argument("--base", default="A", help="기준 조건 (기본 A)")
    q.add_argument("--target", default="C", help="견줄 조건 (기본 C)")
    q.add_argument("--repeats", default="", help="이 회차만 (쉼표 구분, 기본: 전부)")
    q.add_argument("--name", default=None)
    q.add_argument("--seed", type=int, default=7)
    q.add_argument("--raters", type=int, default=0)
    q.add_argument("--out-dir", type=Path, default=BLIND_DIR)

    mp = sub.add_parser("merge-pairs", help="고른 선호 시트들 + 키 → 긴 형식과 선호 비율")
    mp.add_argument("scored", type=Path, nargs="+")
    mp.add_argument("--key", type=Path, default=None)
    mp.add_argument("--name", default=None)
    return p.parse_args(argv)


def _split(value: str) -> set[str]:
    return {v.strip() for v in value.split(",") if v.strip()}


def _filter(rows: list[dict[str, str]], repeats: str, conditions: str = "") -> list[dict[str, str]]:
    keep_rep, keep_cond = _split(repeats), _split(conditions)
    return [
        r
        for r in rows
        if (not keep_rep or str(r.get("repeat", "")) in keep_rep)
        and (not keep_cond or r.get("condition", "") in keep_cond)
    ]


def _write_copies(
    out_dir: Path, stem: str, rows: list[dict[str, str]], columns: list[str], raters: int, seed: int
) -> list[Path]:
    if raters <= 0:
        path = out_dir / f"{stem}.csv"
        write_csv(path, rows, columns)
        return [path]
    paths = []
    for n, copy in enumerate(rater_copies(rows, raters, seed=seed), start=1):
        path = out_dir / f"{stem}-r{n}.csv"
        write_csv(path, copy, columns)
        paths.append(path)
    return paths


def _sheet_stem(path: Path) -> str:
    return _RATER.sub("", path.stem.replace(".scored", ""))


def _rater(path: Path, index: int, total: int) -> str:
    found = _RATER.search(path.stem.replace(".scored", ""))
    if found:
        return f"r{found.group(1)}"
    return f"r{index}" if total > 1 else ""


def _split_key(scored: list[Path], key: Path | None, suffix: str) -> tuple[list[Path], Path]:
    """예전 꼴(`merge 시트 키`)도 받는다: 위치 인자 중 -key.csv로 끝나는 것을 키로 본다."""
    keys = [p for p in scored if p.name.endswith("-key.csv")]
    sheets = [p for p in scored if p not in keys]
    if key is None and keys:
        key = keys[0]
    if not sheets:
        raise SystemExit("채점된 시트가 없다")
    if key is None:
        stem = _sheet_stem(sheets[0])
        base = stem[: -len(suffix)] if suffix and stem.endswith(suffix) else stem
        base = base.removesuffix("-sheet")
        key = sheets[0].with_name(f"{base}{'-pairs' if suffix else ''}-key.csv")
    if not key.is_file():
        raise SystemExit(f"키가 없다: {key} (--key로 준다)")
    return sheets, key


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    if args.command == "build":
        columns = [c.strip() for c in args.columns.split(",") if c.strip()]
        results = _filter(_read_csv(args.results), args.repeats, args.conditions)
        if not results:
            raise SystemExit("고른 회차·조건에 해당하는 결과가 없다")
        build = build_sheet(
            results,
            _read_csv(args.cases),
            seed=args.seed,
            rubric_columns=columns,
            include_original=not args.no_original,
        )
        name = args.name or args.results.stem
        paths = _write_copies(
            args.out_dir,
            f"{name}-sheet",
            build.sheet_rows,
            SHEET_FIXED_COLUMNS + columns,
            args.raters,
            args.seed,
        )
        key = args.out_dir / f"{name}-key.csv"
        write_csv(key, build.key_rows, KEY_COLUMNS)
        conds = sorted({c for k in build.key_rows for c in k["conditions"].split(";")})
        print(f"시트 {len(build.sheet_rows)}줄 → {', '.join(str(p) for p in paths)}")
        print(f"키 → {key}  (채점자에게 주지 않는다. git 제외)")
        print(f"조건: {conds}, 사례 {len({k['case_id'] for k in build.key_rows})}개")
        return 0

    if args.command == "pairs":
        results = _filter(_read_csv(args.results), args.repeats)
        styles = {}
        if args.characters.is_file():
            styles = {c["relation"]: c.get("my_speech_style", "") for c in _read_csv(args.characters)}
        build = build_pairs(
            results,
            _read_csv(args.cases),
            base=args.base,
            target=args.target,
            seed=args.seed,
            style_by_relation=styles,
        )
        name = args.name or args.results.stem
        paths = _write_copies(
            args.out_dir, f"{name}-pairs", build.sheet_rows, PAIR_SHEET_COLUMNS, args.raters, args.seed
        )
        key = args.out_dir / f"{name}-pairs-key.csv"
        write_csv(key, build.key_rows, PAIR_KEY_COLUMNS)
        same = sum(1 for k in build.key_rows if k["same_text"] == "Y")
        print(
            f"선호 시트 {len(build.sheet_rows)}쌍 ({args.base} 대 {args.target}, 같은 문장이라 뺀 쌍 {same})"
        )
        print(f"  → {', '.join(str(p) for p in paths)}")
        print(f"키 → {key}  (채점자에게 주지 않는다. git 제외)")
        return 0

    if args.command == "merge":
        columns = [c.strip() for c in args.columns.split(",") if c.strip()]
        sheets, key = _split_key(args.scored, args.key, "")
        scored = [(_rater(p, i, len(sheets)), _read_csv(p)) for i, p in enumerate(sheets, start=1)]
        long_rows, summary = merge_many(scored, _read_csv(key), columns)
        stem = args.name or _sheet_stem(sheets[0]).removesuffix("-sheet")
        merged = sheets[0].with_name(f"{stem}-merged.csv")
        summary_path = sheets[0].with_name(f"{stem}-summary.csv")
        write_csv(merged, long_rows, list(long_rows[0].keys()) if long_rows else ["item_id"])
        write_csv(summary_path, summary, list(summary[0].keys()) if summary else ["condition"])
        print(f"평가자 {len(sheets)}명 · 긴 형식 {len(long_rows)}줄 → {merged}")
        print(f"조건별 평균 → {summary_path}")
        for row in summary:
            print("  ", row)
        return 0

    # merge-pairs
    sheets, key = _split_key(args.scored, args.key, "-pairs")
    scored = [(_rater(p, i, len(sheets)), _read_csv(p)) for i, p in enumerate(sheets, start=1)]
    long_rows, counts = merge_pairs(scored, _read_csv(key))
    stem = args.name or _sheet_stem(sheets[0])
    merged = sheets[0].with_name(f"{stem}-merged.csv")
    write_csv(
        merged,
        long_rows,
        ["pair_id", "case_id", "repeat", "rater", "side_1", "side_2", "choice", "메모"],
    )
    conds = [c for c in counts if c not in (TIE, "blank", "same_text")]
    decided = sum(counts[c] for c in conds)
    print(f"평가자 {len(sheets)}명 · 판정 {len(long_rows)}건 → {merged}")
    for c in conds:
        rate = f"{counts[c] / decided:.1%}" if decided else "-"
        print(f"  {c} 고름: {counts[c]} ({rate}, 같음·빈칸 뺀 {decided}건 기준)")
    print(
        f"  같음: {counts[TIE]} · 빈칸: {counts['blank']} · "
        f"두 문장이 같아 시트에 없던 쌍: {counts['same_text']}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
