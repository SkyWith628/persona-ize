"""비교 실험의 그림을 그린다(발표용 PNG). matplotlib이 있는 학습 컨테이너에서 돈다. 모델 호출 없음.

`collect_results.py`와 같은 자료를 읽어 `artifacts/experiments/<목록 이름>/figures/`에 쓴다.

    01_data.png            판정 데이터 구성: 묶음별 정상·위반, 라벨별 쌍 수
    02_intermediate.png    사전 적응 학습: 바탕 모델별 KLUE-NLI 정확도와 학습 시간
    03_training_curve.png  기준 실험의 에폭별 학습·검증 손실 (시드마다)
    10_axis_<축>.png       축마다 재현율·오탐률 막대 (시드 표준편차를 오차 막대로)
    20_roc.png             오탐률–재현율 곡선 (실험마다 시드 평균)
    21_synthetic_vs_real.png  합성 시험과 실제 출력의 재현율·오탐률
    22_fraction.png        학습 데이터 양에 따른 재현율
    23_labels.png          라벨별 재현율
    24_cost.png            학습하는 매개변수 수와 재현율, 시드당 학습 시간

    docker compose -f ml/docker-compose.yml run --rm -v "C:/Windows/Fonts:/fonts:ro" train \
        python plot_results.py --grid configs/experiments-v1.json --font /fonts/malgun.ttf

`--font`를 주지 않으면 한글이 깨질 수 있다(컨테이너에 한글 글꼴이 없다).
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from collect_results import AXIS_TITLES, collect, read_json, summarize
from common import ARTIFACTS_DIR, ML_ROOT
from judges import LABELS
from judges.data import is_normal, load_pairs, split_rows

LABEL_KO = {
    "fact_changed": "사실 바뀜",
    "negation_flipped": "부정 뒤집힘",
    "commitment_changed": "약속 바뀜",
    "fact_added": "사실 덧붙음",
}
SPLIT_KO = {"train": "학습", "validation": "검증", "test": "시험"}
MAIN, ACCENT, GREY, WARM = "#2b6cb0", "#c05621", "#a0aec0", "#b83280"
FPR_GRID = [i / 1000 for i in range(0, 1001)]


def mean_curve(curves: Sequence[Sequence[Sequence[float]]]) -> list[float]:
    """시드별 [오탐률, 재현율] 점들을 같은 오탐률 눈금 위에서 평균한 재현율."""
    out = []
    for x in FPR_GRID:
        values = []
        for curve in curves:
            best = 0.0
            for fpr, recall in curve:  # 오탐률이 x 이하인 점 가운데 가장 높은 재현율
                if fpr > x:
                    break
                best = recall
            values.append(best)
        out.append(sum(values) / len(values))
    return out


def setup(font: str | None) -> Any:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager

    if font:
        font_manager.fontManager.addfont(font)
        plt.rcParams["font.family"] = font_manager.FontProperties(fname=font).get_name()
    plt.rcParams.update(
        {
            "axes.unicode_minus": False,
            "figure.dpi": 160,
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "axes.axisbelow": True,
            "grid.alpha": 0.25,
            "font.size": 11,
        }
    )
    return plt


def save(plt: Any, fig: Any, out_dir: Path, name: str, percent: bool = True) -> None:
    from matplotlib.ticker import PercentFormatter

    if percent:  # 비율 축은 퍼센트로 적는다
        for ax in fig.axes:
            if ax.get_ylim()[1] <= 1.2:
                ax.yaxis.set_major_formatter(PercentFormatter(1.0, decimals=None))
    fig.tight_layout()
    fig.savefig(out_dir / name, bbox_inches="tight")
    plt.close(fig)
    print(f"  {name}")


def bar_labels(ax: Any, bars: Any, values: Sequence[float | None], fmt: str = "{:.1%}") -> None:
    for bar, value in zip(bars, values, strict=True):
        if value is not None:
            ax.annotate(
                fmt.format(value),
                (bar.get_x() + bar.get_width() / 2, bar.get_y() + bar.get_height()),
                ha="center",
                va="bottom",
                fontsize=9,
                xytext=(0, 2),
                textcoords="offset points",
            )


def plot_data(plt: Any, out_dir: Path, data_file: str) -> None:
    by_split = split_rows(load_pairs(ML_ROOT / data_file))
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 4.2))
    names = list(SPLIT_KO)
    normal = [sum(1 for r in by_split[n] if is_normal(r)) for n in names]
    violation = [len(by_split[n]) - k for n, k in zip(names, normal, strict=True)]
    xs = range(len(names))
    left.bar(xs, normal, color=GREY, label="정상")
    top = left.bar(xs, violation, bottom=normal, color=MAIN, label="위반")
    bar_labels(left, top, [float(len(by_split[n])) for n in names], "{:,.0f}쌍")
    left.set_xticks(
        list(xs), [f"{SPLIT_KO[n]}\n(초안 {len({r['group_id'] for r in by_split[n]}):,})" for n in names]
    )
    left.set_title(f"묶음별 쌍 수 (모두 {sum(len(v) for v in by_split.values()):,}쌍)")
    left.legend(frameon=False)
    counts = Counter(name for r in by_split["train"] for name in LABELS if r["labels"][name])
    bars = right.bar([LABEL_KO[n] for n in LABELS], [counts[n] for n in LABELS], color=MAIN)
    bar_labels(right, bars, [float(counts[n]) for n in LABELS], "{:,.0f}")
    right.set_title("학습 묶음의 위반 라벨별 쌍 수")
    save(plt, fig, out_dir, "01_data.png", percent=False)


def plot_intermediate(plt: Any, out_dir: Path) -> None:
    summary = read_json(ARTIFACTS_DIR / "runs" / "intermediate-v1" / "summary.json")
    if not summary:
        return
    models = {k: v for k, v in summary["models"].items() if v.get("status") == "done"}
    names = [k.split("/")[-1].split("@")[0] for k in models]
    acc = [v["summary"]["best_klue_val"] for v in models.values()]
    minutes = [v["minutes"] for v in models.values()]
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 4))
    bars = left.bar(names, acc, color=[ACCENT if a == max(acc) else MAIN for a in acc])
    bar_labels(left, bars, acc)
    left.set_ylim(min(acc) - 0.03, max(acc) + 0.02)
    left.set_title("사전 적응 뒤 KLUE-NLI 검증 정확도\n(KorNLI 94만 쌍 1에폭 → KLUE-NLI 2.5만 쌍 3에폭)")
    bars = right.bar(names, minutes, color=GREY)
    bar_labels(right, bars, minutes, "{:.0f}분")
    right.set_title("학습 시간 (RTX 5070 Ti)")
    save(plt, fig, out_dir, "02_intermediate.png")


def plot_training_curve(plt: Any, out_dir: Path, reference: str) -> None:
    results = [read_json(p) for p in sorted((ARTIFACTS_DIR / "runs" / reference).glob("seed*/result.json"))]
    results = [r for r in results if r and r.get("status") == "done"]
    if not results:
        return
    fig, (left, right) = plt.subplots(1, 2, figsize=(11, 4), sharex=True)
    for result in results:
        epochs = [e["epoch"] for e in result["epochs"]]
        left.plot(
            epochs, [e["train_loss"] for e in result["epochs"]], marker="o", label=f"시드 {result['seed']}"
        )
        right.plot(epochs, [e["val_loss"] for e in result["epochs"]], marker="o")
        best = result["best"]
        right.scatter(
            [best["epoch"]], [best["val_loss"]], s=120, facecolors="none", edgecolors=ACCENT, zorder=3
        )
    left.set_title("학습 손실 (에폭 평균)")
    right.set_title("검증 손실 (○ = 남긴 에폭, 그 뒤 나빠지면 멈춤)")
    for ax in (left, right):
        ax.set_xlabel("에폭")
        ax.set_xticks(range(1, max(len(r["epochs"]) for r in results) + 1))
    left.legend(frameon=False, fontsize=9)
    fig.suptitle(f"기준 실험({reference})의 학습 곡선")
    save(plt, fig, out_dir, "03_training_curve.png", percent=False)


def plot_axis(plt: Any, out_dir: Path, axis: str, lines: Sequence[dict[str, Any]]) -> None:
    labels = [("★ " if s["reference"] else "") + s["label"] for s in lines]
    colors = [ACCENT if s["reference"] else MAIN for s in lines]
    fig, (left, right) = plt.subplots(1, 2, figsize=(max(9, 2.2 * len(lines) + 3), 4.4))
    for ax, key, title in (
        (left, "recall", "위반 재현율 (높을수록 좋음)"),
        (right, "fpr", "오탐률 (낮을수록 좋음)"),
    ):
        values = [s[key] or 0.0 for s in lines]
        errors = [s[f"{key}_std"] or 0.0 for s in lines]
        bars = ax.bar(labels, values, yerr=errors, capsize=4, color=colors)
        bar_labels(ax, bars, [s[key] for s in lines])
        ax.set_title(title)
        ax.tick_params(axis="x", labelrotation=20)
        for tick in ax.get_xticklabels():
            tick.set_ha("right")
    low = min(s["recall"] or 0.0 for s in lines)
    left.set_ylim(max(0.0, low - 0.05) if low > 0.8 else 0.0, 1.08)
    right.axhline(0.01, color=GREY, linestyle="--", linewidth=1)
    fig.suptitle(f"{AXIS_TITLES.get(axis, axis)} — 합성 시험 묶음, 오탐률 1%로 맞춘 문턱")
    save(plt, fig, out_dir, f"10_axis_{axis}.png")


def plot_roc(plt: Any, out_dir: Path, lines: Sequence[dict[str, Any]]) -> None:
    fig, ax = plt.subplots(figsize=(7.5, 5.5))
    for s in lines:
        report = read_json(ARTIFACTS_DIR / "runs" / s["name"] / "eval.json")
        curves = [
            seed["test_curve"] for seed in (report or {}).get("seeds", {}).values() if seed.get("test_curve")
        ]
        if not curves:
            continue
        style = {"linewidth": 2.6, "color": ACCENT} if s["reference"] else {"linewidth": 1.4}
        ax.plot(FPR_GRID[1:], mean_curve(curves)[1:], label=s["label"], **style)
    ax.set_xscale("log")
    ax.set_xlim(0.001, 1)
    ax.set_xticks([0.001, 0.01, 0.1, 1], ["0.1%", "1%", "10%", "100%"])
    ax.minorticks_off()
    ax.axvline(0.01, color=GREY, linestyle="--", linewidth=1)
    ax.set_xlabel("오탐률 (로그 눈금, 점선 = 1%)")
    ax.set_ylabel("위반 재현율")
    ax.set_title("오탐률–재현율 곡선 (합성 시험 묶음, 시드 평균)")
    ax.legend(frameon=False, fontsize=8, loc="lower right")
    save(plt, fig, out_dir, "20_roc.png")


def plot_synthetic_vs_real(plt: Any, out_dir: Path, lines: Sequence[dict[str, Any]], note: str) -> None:
    lines = [s for s in lines if s["real_recall"] is not None]
    if not lines:
        return
    labels = [("★ " if s["reference"] else "") + s["label"] for s in lines]
    xs = list(range(len(lines)))
    fig, (left, right) = plt.subplots(1, 2, figsize=(min(18, max(10, 1.0 * len(lines) + 4)), 5.2))
    for ax, key, title in ((left, "recall", "위반 재현율"), (right, "fpr", "오탐률")):
        ax.bar([x - 0.2 for x in xs], [s[key] or 0 for s in lines], 0.4, color=MAIN, label="합성 시험")
        ax.bar(
            [x + 0.2 for x in xs],
            [s[f"real_{key}"] or 0 for s in lines],
            0.4,
            yerr=[s[f"real_{key}_std"] or 0 for s in lines],
            capsize=3,
            color=ACCENT,
            label="실제 출력",
        )
        ax.set_xticks(xs, labels, rotation=30, ha="right", fontsize=9)
        ax.set_title(title)
    left.legend(frameon=False)
    fig.suptitle(f"합성 시험과 실제 첨삭 출력의 차이 (실제 출력의 정답: {note})", fontsize=10)
    save(plt, fig, out_dir, "21_synthetic_vs_real.png")


def plot_fraction(plt: Any, out_dir: Path, lines: Sequence[dict[str, Any]]) -> None:
    lines = sorted((s for s in lines if s["train_rows"]), key=lambda s: s["train_rows"])
    if len(lines) < 2:
        return
    xs = [s["train_rows"] for s in lines]
    fig, ax = plt.subplots(figsize=(7, 4.5))
    for key, label, color in (
        ("recall", "합성 시험 재현율", MAIN),
        ("real_recall", "실제 출력 재현율", ACCENT),
    ):
        if all(s[key] is not None for s in lines):
            ax.errorbar(
                xs,
                [s[key] for s in lines],
                yerr=[s[f"{key}_std"] or 0 for s in lines],
                marker="o",
                capsize=4,
                color=color,
                label=label,
            )
    ax.set_xscale("log")
    ax.set_xticks(xs, [f"{x:,}" for x in xs])
    ax.minorticks_off()
    ax.set_xlabel("학습에 쓴 쌍 수 (로그 눈금)")
    ax.set_ylabel("위반 재현율")
    ax.set_title("학습 데이터 양에 따른 재현율")
    ax.legend(frameon=False)
    save(plt, fig, out_dir, "22_fraction.png")


def plot_labels(plt: Any, out_dir: Path, lines: Sequence[dict[str, Any]]) -> None:
    fig, ax = plt.subplots(figsize=(max(9, 0.9 * len(lines) + 5), 4.6))
    width = 0.8 / len(lines)
    for i, s in enumerate(lines):
        values = [s[f"recall_{name}"] or 0 for name in LABELS]
        ax.bar(
            [x + i * width for x in range(len(LABELS))],
            values,
            width,
            label=s["label"],
            color=ACCENT if s["reference"] else None,
        )
    ax.set_xticks([x + 0.4 - width / 2 for x in range(len(LABELS))], [LABEL_KO[n] for n in LABELS])
    ax.set_ylabel("재현율")
    ax.set_title("라벨별 재현율 (합성 시험 묶음, 그 라벨의 점수가 문턱을 넘은 비율)")
    ax.legend(frameon=False, fontsize=8, ncol=2, loc="lower right")
    save(plt, fig, out_dir, "23_labels.png")


def plot_cost(plt: Any, out_dir: Path, lines: Sequence[dict[str, Any]]) -> None:
    lines = [s for s in lines if s["params_trainable"] and s["recall"] is not None]
    if len(lines) < 2:
        return
    fig, (left, right) = plt.subplots(1, 2, figsize=(12, 4.6))
    for s in lines:
        color = ACCENT if s["reference"] else MAIN
        left.errorbar(
            s["params_trainable"], s["recall"], yerr=s["recall_std"] or 0, marker="o", color=color, capsize=3
        )
        left.annotate(
            s["label"],
            (s["params_trainable"], s["recall"]),
            xytext=(6, 4),
            textcoords="offset points",
            fontsize=8,
        )
    left.set_xscale("log")
    ticks = sorted({s["params_trainable"] for s in lines})
    left.set_xticks(ticks, [f"{t / 1e6:.1f}M" for t in ticks])
    left.minorticks_off()
    left.set_xlabel("학습하는 매개변수 수 (로그 눈금)")
    left.set_ylabel("위반 재현율")
    left.set_title("얼마나 고쳐야 하는가")
    labels = [("★ " if s["reference"] else "") + s["label"] for s in lines]
    bars = right.bar(
        labels, [s["minutes"] or 0 for s in lines], color=[ACCENT if s["reference"] else GREY for s in lines]
    )
    bar_labels(right, bars, [s["minutes"] for s in lines], "{:.1f}분")
    right.tick_params(axis="x", labelrotation=25)
    for tick in right.get_xticklabels():
        tick.set_ha("right")
    right.set_title("시드 하나의 학습 시간")
    save(plt, fig, out_dir, "24_cost.png")


def main(argv: Sequence[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="비교 실험의 그림을 그린다")
    p.add_argument("--grid", required=True, help="실험 목록 JSON (ml/ 기준)")
    p.add_argument("--font", help="한글 글꼴 파일(.ttf). 없으면 한글이 깨질 수 있다")
    args = p.parse_args(sys.argv[1:] if argv is None else argv)
    grid = json.loads((ML_ROOT / args.grid).read_text(encoding="utf-8"))
    rows, missing = collect(grid, ARTIFACTS_DIR / "runs")
    if not rows:
        print("끝난 실험이 없습니다", file=sys.stderr)
        return 1
    summary = summarize(rows)
    by_name = {s["name"]: s for s in summary}
    out_dir = ARTIFACTS_DIR / "experiments" / grid["name"] / "figures"
    out_dir.mkdir(parents=True, exist_ok=True)
    plt = setup(args.font)
    print(f"그림 → {out_dir}" + (f" (결과 없는 실험: {missing})" if missing else ""))

    reference = by_name.get(grid["reference"])
    base = json.loads((ML_ROOT / grid["base_config"]).read_text(encoding="utf-8"))
    plot_data(plt, out_dir, base["data"])
    plot_intermediate(plt, out_dir)
    plot_training_curve(plt, out_dir, grid["reference"])
    for axis in dict.fromkeys(a for s in summary for a in s["axes"].split(";")):
        lines = [s for s in summary if axis in s["axes"].split(";")]
        if len(lines) > 1:
            plot_axis(plt, out_dir, axis, lines)
    trained = [s for s in summary if s["kind"] != "rule"]
    plot_roc(plt, out_dir, trained)
    note = (grid.get("real") or {}).get("labels_note", "")
    plot_synthetic_vs_real(plt, out_dir, trained, note)
    plot_fraction(plt, out_dir, [s for s in summary if "fraction" in s["axes"].split(";")])
    method = [s for s in summary if "method" in s["axes"].split(";")]
    plot_labels(plt, out_dir, method or ([reference] if reference else []))
    plot_cost(plt, out_dir, method)
    return 0


if __name__ == "__main__":
    sys.exit(main())
