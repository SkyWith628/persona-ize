"""비교 실험의 결과를 표로 모은다. 표준 라이브러리만 쓰고 호스트에서 돈다(모델 호출 없음).

`run_experiments.py`가 남긴 run 폴더들(`artifacts/runs/<실험>/`)에서 학습 기록(`seed*/result.json`),
평가(`eval.json`), 실제 출력 채점(`scored-*.json`)을 읽어 `artifacts/experiments/<목록 이름>/`에 쓴다.

    results.csv   실험 × 시드 한 줄 (설정, 학습 규모·시간, 합성 시험·실제 출력 점수)
    summary.csv   실험 한 줄 (시드 평균과 표준편차)
    summary.md    축마다 표 하나 (발표 자료에 옮길 것)

    ../.venv/Scripts/python.exe collect_results.py --grid configs/experiments-v1.json

아직 안 끝난 실험은 빼고 모은다(무엇이 빠졌는지 찍는다). 그림은 `plot_results.py`.
"""

from __future__ import annotations

import argparse
import csv
import json
import statistics
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from common import ARTIFACTS_DIR, ML_ROOT
from judges import LABELS

AXIS_TITLES = {
    "baseline": "기준선 대비",
    "data": "데이터 보강",
    "base": "바탕 모델",
    "intermediate": "사전 적응(중간 학습)",
    "method": "미세조정 기법",
    "loss": "손실 함수",
    "fraction": "학습 데이터 양",
    "v4": "규칙 기반 보강(v4·v5)과 조합",
    "regularize": "지나친 확신 줄이기 (v5 기준)",
}
# 평균·표준편차를 내는 열
METRICS = (
    "recall", "fpr", "auroc", "middle_share", "ece", "rp_recall", "rp_fpr", "real_recall", "real_fpr",
    "val_loss", "epochs_run", "best_epoch", "minutes", "peak_gb",
    *(f"recall_{name}" for name in LABELS),
)  # fmt: skip
CONFIG_COLUMNS = (
    "base", "data_version", "method", "loss", "lr", "epochs_max", "train_fraction", "layer_decay", "lora_r",
)  # fmt: skip
SIZE_COLUMNS = ("train_rows", "train_groups", "params_total", "params_trainable")


def read_json(path: Path) -> dict[str, Any] | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def short_base(base: str | None) -> str:
    """`artifacts/runs/intermediate-v1/skt__A.X-Encoder-base/model` → `A.X-Encoder-base (중간 학습)`."""
    if not base:
        return ""
    parts = Path(base).parts
    if len(parts) >= 2 and parts[-1] == "model":
        return parts[-2].split("__")[-1].split("--")[0] + " (중간 학습)"
    return base.split("/")[-1]


def seed_rows(grid: dict[str, Any], exp: dict[str, Any], runs_dir: Path) -> list[dict[str, Any]]:
    """실험 하나의 시드별 줄. 평가가 없으면 빈 목록."""
    run_dir = runs_dir / exp["name"]
    report = read_json(run_dir / "eval.json")
    if report is None:
        return []
    real_csv = (grid.get("real") or {}).get("csv")
    scored = read_json(run_dir / f"scored-{Path(real_csv).stem}.json") if real_csv else None
    real = ((scored or {}).get("against_labels") or {}).get("per_seed", {})
    rows = []
    for seed, entry in report["seeds"].items():
        result = read_json(run_dir / f"seed{seed}" / "result.json") or {}
        hyper = result.get("hyperparameters", {})
        test, passed = entry["test"], entry.get("test_rule_passed", {})
        if exp.get("kind") == "rule":
            # 규칙은 통과/막음 둘뿐이라 문턱을 맞출 수 없다(오탐률 1% 문턱에서는 아무것도 못 잡는다).
            # 규칙 그대로의 판정(test_at_0.5)을 적고, '규칙 통과' 쌍은 정의상 하나도 못 잡으므로 비운다
            test, passed = entry["test_at_0.5"], {}
        params = result.get("params", {})
        row: dict[str, Any] = {
            "name": exp["name"],
            "label": exp.get("label", exp["name"]),
            "axes": ";".join(exp["axes"]),
            "kind": exp.get("kind", "train"),
            "reference": exp["name"] == grid["reference"],
            "seed": seed,
            "base": short_base(hyper.get("base")),
            "data_version": Path(report["data"]["file"]).parent.name,
            "method": hyper.get("method", "full" if hyper else ""),
            "loss": hyper.get("loss", "bce" if hyper else ""),
            "lr": hyper.get("lr"),
            "epochs_max": hyper.get("epochs"),
            "train_fraction": hyper.get("train_fraction", 1.0 if hyper else None),
            "layer_decay": hyper.get("layer_decay", 1.0 if hyper else None),
            "lora_r": hyper.get("lora_r") if hyper.get("method") == "lora" else None,
            "train_rows": (result.get("rows") or {}).get("train"),
            "train_groups": result.get("train_groups"),
            "params_total": params.get("total"),
            "params_trainable": params.get("trainable"),
            "epochs_run": len(result["epochs"]) if "epochs" in result else None,
            "best_epoch": (result.get("best") or {}).get("epoch"),
            "val_loss": (result.get("best") or {}).get("val_loss"),
            "minutes": result.get("minutes"),
            "peak_gb": result.get("peak_gb"),
            "threshold": entry["threshold"],
            "recall": test["violation_recall"],
            "fpr": test["false_positive_rate"],
            "auroc": test.get("auroc"),
            "middle_share": test.get("middle_share"),
            "ece": test.get("ece"),
            "rp_recall": passed.get("violation_recall"),
            "rp_fpr": passed.get("false_positive_rate"),
            "real_recall": (real.get(seed) or {}).get("violation_recall"),
            "real_fpr": (real.get(seed) or {}).get("false_positive_rate"),
        }
        for name in LABELS:
            row[f"recall_{name}"] = test["labels"][name]["recall"]
        rows.append(row)
    return rows


def fill_full_params(rows: list[dict[str, Any]]) -> None:
    """예전 run은 매개변수 수를 기록하지 않았다. 전체 미세조정이면 '학습하는 수 = 전체 수'이므로,
    같은 바탕 모델의 다른 실험에 적힌 전체 수로 채운다."""
    totals = {r["base"]: r["params_total"] for r in rows if r["params_total"]}
    for row in rows:
        if row["params_total"] is None and row["method"] == "full" and row["base"] in totals:
            row["params_total"] = row["params_trainable"] = totals[row["base"]]


def summarize(rows: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """실험마다 한 줄: 시드 수, 지표의 평균(`<지표>`)과 표준편차(`<지표>_std`)."""
    out = []
    for name in dict.fromkeys(r["name"] for r in rows):
        group = [r for r in rows if r["name"] == name]
        first = group[0]
        line: dict[str, Any] = {k: first[k] for k in ("name", "label", "axes", "kind", "reference")}
        line.update({k: first[k] for k in (*CONFIG_COLUMNS, *SIZE_COLUMNS)})
        line["seeds"] = len(group)
        for metric in METRICS:
            values = [r[metric] for r in group if r[metric] is not None]
            line[metric] = round(statistics.fmean(values), 5) if values else None
            line[f"{metric}_std"] = round(statistics.stdev(values), 5) if len(values) > 1 else None
        out.append(line)
    return out


def pct(mean: float | None, std: float | None = None) -> str:
    if mean is None:
        return "—"
    return f"{mean:.1%}" + (f" ±{std * 100:.1f}" if std is not None else "")


def markdown(grid: dict[str, Any], summary: Sequence[dict[str, Any]], missing: Sequence[str]) -> str:
    """축마다 표 하나. 기준 실험에는 ★."""
    lines = [f"# 비교 실험 결과 ({grid['name']})", ""]
    lines.append(
        "재현율·오탐률은 합성 시험 묶음에서, 검증 묶음의 정상 쌍으로 오탐률 1%에 맞춘 문턱으로 잰 값이다. "
        "±는 시드 사이의 표준편차(%p). '규칙 통과'는 서비스의 규칙 검증이 놓친 쌍만 본 것. "
        "규칙 검증은 문턱이 없어(통과/막음) 규칙 그대로의 판정을 적었다."
    )
    real = grid.get("real") or {}
    if real:
        lines.append(f"실제 출력의 정답: {real.get('labels_note', real.get('labels'))}.")
    if missing:
        lines.append(f"아직 결과가 없는 실험: {', '.join(missing)}.")
    header = (
        "| 실험 | 재현율 | 오탐률 | AUROC | 규칙 통과 재현율 | 실제 재현율 | 실제 오탐률 |"
        " 학습 쌍 | 학습 매개변수 | 에폭 | 시드당 분 |"
    )
    for axis in dict.fromkeys(a for line in summary for a in line["axes"].split(";")):
        lines += ["", f"## {AXIS_TITLES.get(axis, axis)}", "", header, "|" + "---|" * 11]
        for line in (s for s in summary if axis in s["axes"].split(";")):
            trainable = line["params_trainable"]
            lines.append(
                "| "
                + " | ".join(
                    [
                        ("★ " if line["reference"] else "") + line["label"],
                        pct(line["recall"], line["recall_std"]),
                        pct(line["fpr"], line["fpr_std"]),
                        "—" if line["auroc"] is None else f"{line['auroc']:.4f}",
                        pct(line["rp_recall"], line["rp_recall_std"]),
                        pct(line["real_recall"], line["real_recall_std"]),
                        pct(line["real_fpr"], line["real_fpr_std"]),
                        "—" if line["train_rows"] is None else f"{line['train_rows']:,}",
                        "—" if trainable is None else f"{trainable / 1e6:.1f}M",
                        "—" if line["epochs_run"] is None else f"{line['epochs_run']:.1f}",
                        "—" if line["minutes"] is None else f"{line['minutes']:.1f}",
                    ]
                )
                + " |"
            )
    return "\n".join(lines) + "\n"


def write_csv(path: Path, rows: Sequence[dict[str, Any]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)


def collect(grid: dict[str, Any], runs_dir: Path) -> tuple[list[dict[str, Any]], list[str]]:
    rows: list[dict[str, Any]] = []
    missing: list[str] = []
    for exp in grid["experiments"]:
        found = seed_rows(grid, exp, runs_dir)
        if found:
            rows.extend(found)
        else:
            missing.append(exp["name"])
    fill_full_params(rows)
    return rows, missing


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="비교 실험 결과를 표로 모은다")
    p.add_argument("--grid", required=True, help="실험 목록 JSON (ml/ 기준)")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    grid = json.loads((ML_ROOT / args.grid).read_text(encoding="utf-8"))
    rows, missing = collect(grid, ARTIFACTS_DIR / "runs")
    if not rows:
        print("끝난 실험이 없습니다", file=sys.stderr)
        return 1
    out_dir = ARTIFACTS_DIR / "experiments" / grid["name"]
    out_dir.mkdir(parents=True, exist_ok=True)
    summary = summarize(rows)
    write_csv(out_dir / "results.csv", rows)
    write_csv(out_dir / "summary.csv", summary)
    text = markdown(grid, summary, missing)
    (out_dir / "summary.md").write_text(text, encoding="utf-8")
    print(text)
    print(f"→ {out_dir} (results.csv {len(rows)}줄, summary.csv {len(summary)}줄)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
