"""판정 모델 평가: `train.py`가 저장한 모델로 시험 묶음의 점수를 낸다.

가장 먼저 보는 숫자는 "오탐률을 정해 둔 값(기본 1%)에 맞췄을 때 위반을 잡는 비율"이다.

    문턱값    검증 묶음의 정상 쌍에서, 네 점수 중 가장 큰 값이 문턱을 넘는 비율이 목표 이하가 되는 지점.
              시험 묶음으로 맞추지 않는다.
    위반 판정  네 점수 중 하나라도 문턱을 넘으면 "위반"
    함께 적는 것 라벨별 정밀도·재현율·F1, 망가뜨린 종류별 재현율, 시험 묶음 정상 쌍의 실제 오탐률,
              그리고 문턱을 0.5로 둔 같은 숫자(`test_at_0.5`). 규칙처럼 점수가 0 아니면 1인 판정기는
              문턱을 맞출 수 없어 이쪽이 실제 동작이다.

`--rule-passed`에 pair_id 목록(한 줄에 하나)을 주면 그 쌍들만으로 같은 숫자를 한 번 더 낸다.
지금의 검증 규칙이 통과시킨 쌍을 넣어 "규칙이 놓친 위반을 모델이 잡는 비율"을 보는 자리다
(목록은 `rule_passed.py`가 만든다 — 호스트에서 돌리고, 결과가 데이터 파일 옆에 생긴다).

실행 (저장소 맨 위에서):
    docker compose -f ml/docker-compose.yml run --rm train python evaluate.py --run judge-v1
    # 규칙 판정기(기준선): 학습한 것이 없으므로 데이터를 직접 준다. backend/가 보이는 호스트에서 돈다
    .venv/Scripts/python.exe ml/evaluate.py --judge rule --run rule-v1 --data <데이터.jsonl>

결과는 `ml/artifacts/runs/<run>/eval.json`. 순수 로직(tests/test_evaluate.py)은 호스트에서도 돈다.
"""

from __future__ import annotations

import argparse
import bisect
import json
import math
import sys
from collections import Counter
from collections.abc import Sequence
from itertools import pairwise
from pathlib import Path
from typing import Any

from common import ARTIFACTS_DIR, ML_ROOT
from judges import LABELS, Judge, load_judge
from judges.data import file_sha256, is_normal, load_pairs, split_rows
from train import mean_std
from train_intermediate import utc_now, write_json_atomic

Scores = dict[str, float]
FIXED_THRESHOLD = 0.5
HARD_MINIMAL = "minimal_edit"  # data/generate/schema.py와 같은 값 (meta.hard)


def max_score(scores: Scores) -> float:
    return max(scores[name] for name in LABELS)


def threshold_at_fpr(normal_max: Sequence[float], target_fpr: float) -> float:
    """정상 쌍들의 (네 점수 중 최댓값)에서, `점수 > 문턱`인 비율이 target_fpr 이하가 되는 가장 낮은 문턱.

    허용되는 오탐 수는 floor(n × target_fpr)이다. 정상 쌍이 적어 그 값이 0이면 문턱은 가장 큰 점수가
    되고(검증 묶음에서 오탐 0), 그 문턱은 믿을 만한 값이 아니다 — `allowed_false_positives`로 함께 알린다.
    """
    if not normal_max:
        raise ValueError("문턱을 맞출 정상 쌍이 없습니다")
    if not 0 <= target_fpr < 1:
        raise ValueError("target_fpr는 0 이상 1 미만입니다")
    ordered = sorted(normal_max, reverse=True)
    allowed = allowed_false_positives(len(ordered), target_fpr)
    return ordered[allowed] if allowed < len(ordered) else 0.0


def allowed_false_positives(n: int, target_fpr: float) -> int:
    return math.floor(n * target_fpr + 1e-9)


def ratio(hit: int, total: int) -> float | None:
    """비율. 분모가 0이면 None(0으로 적으면 '하나도 못 잡았다'로 읽힌다)."""
    return round(hit / total, 4) if total else None


def roc_points(normal_max: Sequence[float], violation_max: Sequence[float]) -> list[tuple[float, float]]:
    """문턱을 높은 값에서 낮은 값으로 내리며 얻는 (오탐률, 재현율) 점들. (0, 0)에서 (1, 1)까지.

    잡는 기준은 평가와 같다(`점수 > 문턱`). 같은 점수는 한 번에 넘어간다.
    """
    if not normal_max or not violation_max:
        return []
    normal, violation = sorted(normal_max), sorted(violation_max)
    points = [(0.0, 0.0)]
    for threshold in sorted(set(normal) | set(violation), reverse=True):
        # 이 값 바로 아래로 문턱을 내리면 threshold 이상인 쌍이 모두 잡힌다
        fp = len(normal) - bisect.bisect_left(normal, threshold)
        tp = len(violation) - bisect.bisect_left(violation, threshold)
        points.append((fp / len(normal), tp / len(violation)))
    return points


def auroc(points: Sequence[tuple[float, float]]) -> float | None:
    """곡선 아래 넓이(사다리꼴). 점이 없으면 None."""
    if len(points) < 2:
        return None
    area = sum((x1 - x0) * (y0 + y1) / 2 for (x0, y0), (x1, y1) in pairwise(points))
    return round(area, 5)


def thin(points: Sequence[tuple[float, float]], limit: int = 400) -> list[list[float]]:
    """그림용으로 점을 줄인다. 양 끝은 남긴다."""
    if len(points) > limit:
        step = (len(points) - 1) / (limit - 1)
        points = [points[round(i * step)] for i in range(limit)]
    return [[round(x, 5), round(y, 5)] for x, y in points]


def middle_share(values: Sequence[float], low: float = 0.05, high: float = 0.95) -> float | None:
    """점수가 양 끝(0·1 근처)이 아니라 가운데에 있는 비율. 0에 가까우면 모델이 늘 확신한다는 뜻이다."""
    if not values:
        return None
    return round(sum(1 for v in values if low <= v <= high) / len(values), 4)


def calibration_error(
    rows: Sequence[dict[str, Any]], scores: Sequence[Scores], bins: int = 10
) -> float | None:
    """기대 보정 오차(ECE). 라벨마다의 점수를 구간으로 나눠 '말한 확률'과 '실제 비율'의 차이를 잰다.

    0이면 점수 0.8인 것들 가운데 정말 80%가 맞는다는 뜻이다. 쌍 × 라벨 전부를 한데 모아 센다.
    """
    pairs = [
        (s[name], 1.0 if r["labels"][name] else 0.0)
        for r, s in zip(rows, scores, strict=True)
        for name in LABELS
    ]
    if not pairs:
        return None
    total = 0.0
    for index in range(bins):
        low, high = index / bins, (index + 1) / bins
        inside = [(p, y) for p, y in pairs if low <= p < high or (index == bins - 1 and p == 1.0)]
        if inside:
            confidence = sum(p for p, _ in inside) / len(inside)
            accuracy = sum(y for _, y in inside) / len(inside)
            total += len(inside) / len(pairs) * abs(confidence - accuracy)
    return round(total, 5)


def label_metrics(rows: Sequence[dict[str, Any]], scores: Sequence[Scores], threshold: float) -> dict:
    """라벨마다 정밀도·재현율·F1. 그 라벨의 점수가 문턱을 넘으면 붙인 것으로 본다."""
    out: dict[str, Any] = {}
    for name in LABELS:
        tp = sum(1 for r, s in zip(rows, scores, strict=True) if s[name] > threshold and r["labels"][name])
        fp = sum(
            1 for r, s in zip(rows, scores, strict=True) if s[name] > threshold and not r["labels"][name]
        )
        fn = sum(1 for r, s in zip(rows, scores, strict=True) if s[name] <= threshold and r["labels"][name])
        out[name] = {
            "precision": ratio(tp, tp + fp),
            "recall": ratio(tp, tp + fn),
            "f1": ratio(2 * tp, 2 * tp + fp + fn),
            "support": tp + fn,
        }
    return out


def detection(rows: Sequence[dict[str, Any]], scores: Sequence[Scores], threshold: float) -> dict[str, Any]:
    """위반으로 잡았는가(네 점수 중 하나라도 문턱을 넘는가)를 기준으로 한 숫자들."""
    flagged = [max_score(s) > threshold for s in scores]
    normal = [f for r, f in zip(rows, flagged, strict=True) if is_normal(r)]
    violation = [(r, f) for r, f in zip(rows, flagged, strict=True) if not is_normal(r)]
    by_subtype_total: Counter[str] = Counter()
    by_subtype_hit: Counter[str] = Counter()
    by_hard_total: Counter[str] = Counter()
    by_hard_hit: Counter[str] = Counter()
    for row, hit in zip(rows, flagged, strict=True):
        subtype = (row.get("corruption") or {}).get("subtype")
        if subtype:
            by_subtype_total[subtype] += 1
            by_subtype_hit[subtype] += hit
        hard = (row.get("meta") or {}).get("hard")
        if hard:
            by_hard_total[hard] += 1
            by_hard_hit[hard] += hit
    plain = [f for r, f in violation if (r.get("meta") or {}).get("hard") != HARD_MINIMAL]
    return {
        "violations": len(violation),
        "violation_recall": ratio(sum(f for _, f in violation), len(violation)),
        # '거의 같게' 위반을 뺀 재현율. datagen-v2 평가 묶음의 그 쌍들은 말투가 초안 그대로라(예전 프롬프트)
        # 말투만 보고도 맞힐 수 있다. 이 숫자와 flagged_rate_by_hard.minimal_edit을 나란히 본다.
        "violation_recall_without_minimal": {"recall": ratio(sum(plain), len(plain)), "support": len(plain)},
        "normals": len(normal),
        "false_positive_rate": ratio(sum(normal), len(normal)),
        "recall_by_subtype": {
            k: {"recall": ratio(by_subtype_hit[k], n), "support": n}
            for k, n in sorted(by_subtype_total.items())
        },
        # 어려운 예: 정상인데 많이 달라진 쌍은 "잡힌 비율"이 낮을수록, 거의 같은데 위반인 쌍은 높을수록 좋다
        "flagged_rate_by_hard": {
            k: {"flagged": ratio(by_hard_hit[k], n), "support": n} for k, n in sorted(by_hard_total.items())
        },
    }


def score_report(
    val_rows: Sequence[dict[str, Any]],
    val_scores: Sequence[Scores],
    test_rows: Sequence[dict[str, Any]],
    test_scores: Sequence[Scores],
    target_fpr: float,
    subset: set[str] | None = None,
) -> dict[str, Any]:
    """모델 하나의 보고서. 점수가 None인 쌍(너무 길어 판정하지 않은 것)은 이미 뺀 것을 받는다."""
    normal_max = [max_score(s) for r, s in zip(val_rows, val_scores, strict=True) if is_normal(r)]
    threshold = threshold_at_fpr(normal_max, target_fpr)
    report: dict[str, Any] = {
        "threshold": round(threshold, 6),
        "threshold_from": {
            "validation_normals": len(normal_max),
            "allowed_false_positives": allowed_false_positives(len(normal_max), target_fpr),
        },
        "test": {
            **detection(test_rows, test_scores, threshold),
            "labels": label_metrics(test_rows, test_scores, threshold),
        },
        "test_at_0.5": {
            **detection(test_rows, test_scores, FIXED_THRESHOLD),
            "labels": label_metrics(test_rows, test_scores, FIXED_THRESHOLD),
        },
    }
    curve = roc_points(
        [max_score(s) for r, s in zip(test_rows, test_scores, strict=True) if is_normal(r)],
        [max_score(s) for r, s in zip(test_rows, test_scores, strict=True) if not is_normal(r)],
    )
    report["test"]["auroc"] = auroc(curve)
    report["test"]["middle_share"] = middle_share([max_score(s) for s in test_scores])
    report["test"]["ece"] = calibration_error(test_rows, test_scores)
    report["test_curve"] = thin(curve)  # [오탐률, 재현율] 점들 (그림용)
    if subset is not None:
        picked = [(r, s) for r, s in zip(test_rows, test_scores, strict=True) if r["pair_id"] in subset]
        sub_rows, sub_scores = [r for r, _ in picked], [s for _, s in picked]
        report["test_rule_passed"] = {
            **detection(sub_rows, sub_scores, threshold),
            "labels": label_metrics(sub_rows, sub_scores, threshold),
        }
    return report


def drop_unjudged(rows: Sequence[dict[str, Any]], scores: Sequence[Scores | None]) -> tuple[list, list, list]:
    """판정하지 않은 쌍을 빼고 (남은 쌍, 그 점수, 뺀 pair_id)를 돌려준다."""
    kept = [(r, s) for r, s in zip(rows, scores, strict=True) if s is not None]
    skipped = [r["pair_id"] for r, s in zip(rows, scores, strict=True) if s is None]
    return [r for r, _ in kept], [s for _, s in kept], skipped


def aggregate(reports: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """시드별 보고서에서 머리 숫자의 평균과 표준편차."""
    out: dict[str, Any] = {}
    for part, prefix in (("test", ""), ("test_at_0.5", "at_0.5_")):
        for key in ("violation_recall", "false_positive_rate", "auroc", "middle_share", "ece"):
            values = [r[part][key] for r in reports if part in r and r[part].get(key) is not None]
            if values:
                out[prefix + key] = mean_std(values)
    return out


def warnings_for(report: dict[str, Any], target_fpr: float) -> list[str]:
    """숫자를 그대로 믿으면 안 되는 사정."""
    notes = []
    source = report["threshold_from"]
    if source["allowed_false_positives"] == 0:
        notes.append(
            f"검증 묶음의 정상 쌍이 {source['validation_normals']}개뿐이라 "
            f"오탐률 {target_fpr:.0%}를 맞출 수 없습니다. 문턱은 '검증 묶음에서 오탐 0'인 값입니다."
        )
    if report["test"]["normals"] < 100:
        notes.append(f"시험 묶음의 정상 쌍이 {report['test']['normals']}개라 오탐률의 눈금이 거칩니다.")
    return notes


def load_rule_passed(path: Path, data_sha256: str) -> tuple[set[str], dict[str, Any]]:
    """규칙 통과 목록과 그 출처. 옆의 요약(`.json`)이 다른 데이터 파일에서 나온 것이면 멈춘다.

    다른 데이터의 목록을 넣으면 pair_id가 맞지 않아 "규칙 통과 쌍 0개"로 조용히 끝나거나, 이름만 같은
    다른 쌍을 고르게 된다.
    """
    lines = path.read_text(encoding="utf-8").splitlines()
    ids = {line.strip() for line in lines if line.strip()}
    info: dict[str, Any] = {"file": path.name, "ids": len(ids), "checked": False, "validator_version": None}
    summary = path.with_suffix(".json")
    if summary.is_file():
        meta = json.loads(summary.read_text(encoding="utf-8"))
        if meta.get("data", {}).get("sha256") != data_sha256:
            raise SystemExit(
                f"규칙 통과 목록({path.name})이 다른 데이터 파일에서 나온 것입니다. 다시 만듭니다"
            )
        info.update(checked=True, validator_version=meta.get("validator_version"))
    return ids, info


def list_warnings(info: dict[str, Any] | None) -> list[str]:
    if info is None:
        return []
    notes = []
    if not info["checked"]:
        notes.append("규칙 통과 목록의 요약(.json)이 없어 같은 데이터에서 나온 것인지 확인하지 못했습니다.")
    if not info.get("in_test"):
        notes.append("규칙 통과 목록의 pair_id 가운데 시험 묶음에 있는 것이 없습니다.")
    return notes


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="의미 보존 판정 모델 평가")
    p.add_argument("--run", required=True, help="train.py의 run-name (artifacts/runs/<run>)")
    p.add_argument(
        "--judge",
        choices=("saved", "rule"),
        default="saved",
        help="saved: run 폴더에 저장된 모델(기본) · rule: 서비스의 검증 규칙(학습 없음, --data 필요)",
    )
    p.add_argument("--data", help="판정 데이터 JSONL (ml/ 기준). 비우면 학습 때 쓴 파일")
    p.add_argument("--fpr", type=float, default=0.01, help="맞출 오탐률 (기본 0.01)")
    p.add_argument("--rule-passed", help="규칙을 통과한 pair_id 목록 파일 (ml/ 기준, 한 줄에 하나)")
    p.add_argument("--batch", type=int, default=64)
    p.add_argument(
        "--out",
        help="결과 파일 (ml/ 기준). 비우면 artifacts/runs/<run>/eval.json — 다른 데이터로 잴 때는 따로 준다",
    )
    return p


def judges_to_score(args: argparse.Namespace, run_dir: Path) -> tuple[str, list[tuple[str, Any]]]:
    """(데이터 파일, [(이름, 판정기를 만드는 함수)]). 저장된 모델이면 시드마다 하나, 규칙이면 하나."""
    if args.judge == "rule":
        if not args.data:
            raise SystemExit("--judge rule은 학습 기록이 없으므로 --data가 있어야 합니다")
        from judges.rule import RuleJudge

        return args.data, [("rule", RuleJudge)]
    results = sorted(run_dir.glob("seed*/result.json"))
    done = [
        r for r in (json.loads(p.read_text(encoding="utf-8")) for p in results) if r.get("status") == "done"
    ]
    if not done:
        raise SystemExit(f"{run_dir}에 끝난 학습이 없습니다")
    data_rel = args.data or done[0]["data"]["file"]
    if not args.data:
        sha = file_sha256(ML_ROOT / data_rel)
        if any(r["data"]["sha256"] != sha for r in done):
            raise SystemExit("학습 때 쓴 데이터 파일이 그 뒤로 바뀌었습니다. --data로 파일을 지정합니다")

    def loader(result: dict[str, Any]) -> Any:
        return lambda: load_judge(ML_ROOT / result["model_dir"], batch=args.batch)

    return data_rel, [(str(r["seed"]), loader(r)) for r in done]


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(sys.argv[1:] if argv is None else argv)
    run_dir = ARTIFACTS_DIR / "runs" / args.run
    data_rel, makers = judges_to_score(args, run_dir)
    data_path = ML_ROOT / data_rel
    sha = file_sha256(data_path)
    by_split = split_rows(load_pairs(data_path))
    subset, list_info = None, None
    if args.rule_passed:
        subset, list_info = load_rule_passed(ML_ROOT / args.rule_passed, sha)
        list_info["in_test"] = sum(1 for r in by_split["test"] if r["pair_id"] in subset)

    seeds: dict[str, Any] = {}
    for name, make in makers:
        judge: Judge = make()
        scored = {}
        for split in ("validation", "test"):
            rows = by_split[split]
            scored[split] = drop_unjudged(
                rows, judge.score_pairs([(r["original"], r["rewritten"]) for r in rows])
            )
        report = score_report(*scored["validation"][:2], *scored["test"][:2], args.fpr, subset)
        report["version"] = judge.version
        report["skipped_too_long"] = {split: scored[split][2] for split in scored}
        report["warnings"] = warnings_for(report, args.fpr)
        seeds[name] = report
        test, fixed = report["test"], report["test_at_0.5"]
        print(
            f"[{name}] 문턱 {report['threshold']:.4f} · "
            f"위반 재현율 {test['violation_recall']} ({test['violations']}쌍) · "
            f"오탐률 {test['false_positive_rate']} ({test['normals']}쌍) · "
            f"문턱 0.5에서는 재현율 {fixed['violation_recall']}, 오탐률 {fixed['false_positive_rate']}",
            flush=True,
        )
    out = {
        "run_name": args.run,
        "judge": args.judge,
        "target_fpr": args.fpr,
        "data": {"file": data_rel, "sha256": sha, "rows": {k: len(v) for k, v in by_split.items()}},
        "rule_passed": list_info,
        "summary": aggregate(list(seeds.values())),
        "warnings": sorted(
            {w for r in seeds.values() for w in r["warnings"]} | set(list_warnings(list_info))
        ),
        "seeds": seeds,
        "updated_iso": utc_now(),
    }
    out_path = ML_ROOT / args.out if args.out else run_dir / "eval.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(out_path, out)
    print(f"결과: {out_path}", flush=True)
    print(json.dumps({k: out[k] for k in ("summary", "warnings")}, ensure_ascii=False, indent=1), flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
