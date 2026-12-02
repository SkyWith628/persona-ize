"""생성 CLI.

    # ml/ 에서 (컨테이너 안에서는 /work)
    python -m data.generate --provider fake --groups 100 --seed 42 --dry-run
    python -m data.generate --provider fake --groups 100 --seed 42
    python -m data.generate.validate artifacts/data/datagen-v1/fake-v1-seed42.jsonl

- `--dry-run`은 계획만 찍는다. 프로바이더를 만들지도 않는다.
- `--provider anthropic`은 `--yes-spend`와 `--max-calls`가 둘 다 있어야 돈다. 예산 승인 없이 실수로
  돌지 않게 하는 문이다.
- 같은 `--out`으로 다시 돌리면 이미 쓴 묶음은 건너뛴다. `--groups`를 늘려도 앞쪽 묶음은 그대로다.
- `--only-splits validation,test`는 그 묶음의 초안만 만든다. 계획(어느 초안이 어느 묶음인가)은
  그대로라서, 평가용 묶음을 먼저 만들고 같은 명령에서 이 옵션을 떼어 학습 묶음을 이어 만들 수 있다.
- 결과는 기본으로 `ml/artifacts/data/<설정 버전>/`에 쓴다 (git이 무시).
- `--provider file --responses <jsonl> --source-name <이름>`은 다른 곳에서 받아 온 응답을 읽는다(모델 호출
  없음). 응답이 있는 묶음만 만들고, 묶음 이름은 같은 설정의 anthropic 계획과 같다 — Claude가 만든 쌍과 묶음
  단위로 짝지을 수 있다. 요청은 `python -m data.generate.external export`가 쓴다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import time
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import paths
from .plan import (
    ConfigError,
    GroupSpec,
    Plan,
    build_plan,
    config_digest,
    load_config,
    parse_only_splits,
    parse_ratios,
    select_groups,
    summarize,
)
from .prompt import PromptSet, load_prompts, render_user
from .providers import PROVIDER_NAMES, Provider, make_provider
from .schema import GenerationError, build_rows
from .taxonomy import SUBTYPE_BY_KEY

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2
MAX_FAILURES_IN_A_ROW = 5  # 잇달아 이만큼 실패하면 멈춘다. 돈만 쓰고 아무것도 못 얻는 일을 막는다
# dry-run이 찍는 토큰 어림에 쓰는 가정. 잰 값이 아니다.
TOKENS_PER_CHAR = (0.7, 1.5)  # 한글 1자가 몇 토큰인가의 아래·위
CHARS_PER_TEXT = 70  # 초안이나 고친 문장 하나의 길이
JSON_TOKENS_PER_PAIR = 40  # 키 이름·라벨 넷·따옴표
SOURCE_NAME = re.compile(r"^[a-z0-9][a-z0-9.-]{0,39}$")  # 결과 줄의 source(external-<이름>)에 들어간다
BUDGET_LINE = "실제 생성(--provider anthropic)은 예산 승인이 있어야 합니다. 승인 전에는 돌리지 않습니다."


@dataclass
class RunTotals:
    calls: int = 0
    groups_written: int = 0
    pairs_written: int = 0
    pairs_rejected: int = 0
    groups_failed: int = 0
    stopped_by_cap: bool = False
    aborted: bool = False


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="data.generate", description="의미 보존 판정 모델의 합성 학습 데이터를 만든다"
    )
    p.add_argument("--provider", choices=PROVIDER_NAMES, default="fake")
    p.add_argument("--groups", type=int, required=True, help="만들 묶음(초안) 수. 묶음 하나가 호출 하나")
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--out", type=Path, default=None, help="JSONL 경로 (기본: ml/artifacts/data/<버전>/…)")
    p.add_argument("--split-ratios", default=None, help="예: train=0.8,validation=0.1,test=0.1")
    p.add_argument(
        "--only-splits", default=None, help="이 묶음의 초안만 만든다. 예: validation,test (계획은 그대로)"
    )
    p.add_argument("--config", type=Path, default=paths.DEFAULT_CONFIG)
    p.add_argument("--eval-cases", type=Path, default=None, help="평가 사례 CSV (기본: evals/eval_cases.csv)")
    p.add_argument("--dry-run", action="store_true", help="계획만 찍는다. 모델을 부르지 않는다")
    p.add_argument("--model", default=None, help="anthropic 모델 이름 (없으면 설정 파일의 anthropic.model)")
    p.add_argument(
        "--effort", default=None, help="output_config.effort (없으면 설정 파일의 anthropic.effort)"
    )
    p.add_argument("--max-calls", type=int, default=None, help="이번 실행에서 부를 수 있는 호출 수의 상한")
    p.add_argument("--yes-spend", action="store_true", help="실제 모델 호출에 돈이 드는 것을 알고 돌린다")
    p.add_argument("--responses", type=Path, default=None, help="--provider file: 받아 온 응답 JSONL")
    p.add_argument(
        "--source-name",
        default=None,
        help="--provider file: 응답을 만든 모델의 짧은 이름 (소문자·숫자·.·-). "
        "결과의 source가 external-<이름>",
    )
    return p


# ---------------------------------------------------------------- 문
def spend_guard(args: argparse.Namespace, config: dict[str, Any]) -> list[str]:
    """실제 모델을 부르기 전에 통과해야 하는 조건. 빠진 것을 돌려준다(비어 있으면 통과)."""
    if args.provider != "anthropic":
        return []
    problems = []
    if not args.yes_spend:
        problems.append("--yes-spend가 없습니다 (실제 호출에는 돈이 듭니다)")
    if args.max_calls is None or args.max_calls < 1:
        problems.append("--max-calls N이 없습니다 (이번 실행의 호출 상한)")
    if not (args.model or config["anthropic"].get("model")):
        problems.append("모델 이름이 없습니다 (--model 또는 설정 파일의 anthropic.model)")
    return problems


def file_problems(args: argparse.Namespace) -> list[str]:
    """--provider file에 빠진 것. 비어 있으면 통과."""
    if args.provider != "file":
        return []
    problems = []
    if args.responses is None:
        problems.append("--responses <응답 JSONL>이 없습니다")
    elif not args.responses.is_file():
        problems.append(f"응답 파일이 없습니다: {args.responses}")
    if not args.source_name or not SOURCE_NAME.match(args.source_name):
        problems.append("--source-name이 없거나 모양이 다릅니다 (소문자·숫자·.·-, 40자 이하. 예: model-a)")
    return problems


def source_names(args: argparse.Namespace, config: dict[str, Any]) -> dict[str, str]:
    """결과 줄의 source와 묶음 이름 앞부분. file은 묶음 이름을 anthropic 계획과 같게 둔다."""
    if args.provider == "file":
        return {
            "source": f"external-{args.source_name}",
            "id_prefix": config["sources"]["anthropic"]["id_prefix"],
        }
    return config["sources"][args.provider]


def anthropic_settings(args: argparse.Namespace, config: dict[str, Any]) -> dict[str, Any]:
    cfg = config["anthropic"]
    return {
        "model": args.model or cfg.get("model"),
        "effort": args.effort or cfg["effort"],
        "max_tokens": cfg["max_tokens"],
        "timeout_seconds": cfg["timeout_seconds"],
        "max_retries": cfg["max_retries"],
    }


# ---------------------------------------------------------------- 이어 만들기
def load_done(out: Path) -> dict[str, dict[str, Any]]:
    """이미 쓴 묶음: group_id → 첫 줄. 끝이 잘린 줄이 있으면 그 묶음을 지우고 파일을 고쳐 쓴다."""
    if not out.is_file():
        return {}
    lines = out.read_text(encoding="utf-8").splitlines()
    rows: list[dict[str, Any]] = []
    broken = False
    for line in lines:
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            broken = True
            break
    if broken:
        # 쓰다가 끊긴 것. 묶음은 한 번에 쓰므로 마지막 묶음만 반쯤 쓰였을 수 있다.
        last = rows[-1]["group_id"] if rows else None
        rows = [r for r in rows if r["group_id"] != last]
        text = "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        out.write_text(text, encoding="utf-8", newline="\n")  # Windows에서 \r\n이 되지 않게
        print(f"끝이 잘린 줄이 있어 마지막 묶음({last})을 지우고 다시 만듭니다.")
    done: dict[str, dict[str, Any]] = {}
    for row in rows:
        done.setdefault(row["group_id"], row)
    return done


def check_resume(plan: Plan, done: dict[str, dict[str, Any]], source: str) -> list[str]:
    """이미 쓴 묶음이 지금 계획과 같은 것인지. 다르면 섞이면 안 되므로 멈춘다."""
    specs = {g.group_id: g for g in plan.groups}
    problems = []
    for group_id, row in done.items():
        spec = specs.get(group_id)
        if spec is None:
            continue  # --groups를 줄여서 돌린 경우. 건드리지 않는다
        template = row.get("meta", {}).get("template_id")
        if (
            row.get("split") != spec.split
            or template != spec.scenario.template_id
            or row.get("source") != source
        ):
            problems.append(group_id)
    return problems


def meta_path(out: Path) -> Path:
    return out.with_name(out.name + ".meta.json")


def rejects_path(out: Path) -> Path:
    return out.with_name(out.name + ".rejects.jsonl")


def progress_path(out: Path) -> Path:
    return out.with_name(out.name + ".progress.json")


def write_progress(out: Path, data: dict[str, Any]) -> None:
    """진행 상황 한 장(덮어쓰기). 로컬 모니터(monitor/datagen.html)가 읽는다. 못 써도 생성은 계속한다."""
    path = progress_path(out)
    tmp = path.with_name(path.name + ".tmp")
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        pass


def check_meta(out: Path, fingerprint: dict[str, Any]) -> list[str]:
    path = meta_path(out)
    if not path.is_file():
        return []
    old = json.loads(path.read_text(encoding="utf-8")).get("fingerprint", {})
    return [f"{k}: 전에는 {old.get(k)!r}, 지금은 {v!r}" for k, v in fingerprint.items() if old.get(k) != v]


def write_meta(out: Path, fingerprint: dict[str, Any], run: dict[str, Any]) -> None:
    path = meta_path(out)
    data = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {"runs": []}
    data["fingerprint"] = fingerprint
    data["runs"].append(run)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------- 찍기
def format_plan(
    summary: dict[str, Any],
    *,
    args: argparse.Namespace,
    out: Path,
    prompts: PromptSet,
    user_chars: float,
) -> str:
    s = summary
    lines = [
        f"계획 (provider={args.provider}, seed={args.seed}, config={args.config.name}, "
        f"prompt={prompts.version})",
        f"  결과 파일: {out}",
        f"  묶음(초안): {s['groups']}개 · 이미 만든 것 {s['groups_done']}개",
        f"  호출: {s['calls']}회 (묶음 하나에 한 번)"
        + (f" — {args.only_splits} 묶음의 초안 {s['groups_selected']}개만" if args.only_splits else ""),
        f"  쌍: {s['pairs']}개 = 정상 {s['normal_pairs']} + 위반 {s['violation_pairs']}",
        f"    정상: 충실히 고친 것 {s['normal_faithful']} + 많이 달라졌는데 정상 {s['normal_restyled']}",
        f"    위반: 거의 같은데 위반 {s['violation_minimal_edit']}, 라벨 둘 {s['violation_multi_label']}",
        "  묶음 나누기 (상황 틀은 겹치지 않는다):",
    ]
    for name, row in s["splits"].items():
        lines.append(
            f"    {name:<10} 초안 {row['groups']:>5} · 쌍 {row['pairs']:>6} "
            f"(정상 {row['normal']}, 위반 {row['violation']}) · "
            f"상황 틀 {row['templates_used']}/{row['templates_assigned']}"
        )
    lines.append("  종류별 위반 쌍:")
    for key, count in s["subtypes"].items():
        lines.append(f"    {SUBTYPE_BY_KEY[key].label:<19} {key:<24} {count:>6}")
    lines.append("  라벨별 켜진 쌍: " + ", ".join(f"{k} {v}" for k, v in s["labels"].items()))
    lines.append("  상대별 초안: " + ", ".join(f"{k} {v}" for k, v in s["relations"].items()))
    lines.append(
        f"  프롬프트 크기: system {len(prompts.system)}자 (호출마다 같음, 캐시 대상) + "
        f"user 평균 {user_chars:.0f}자"
    )
    pairs_per_call = s["pairs"] / s["groups"] if s["groups"] else 0.0
    in_chars = len(prompts.system) + user_chars
    out_chars = (pairs_per_call + 1) * CHARS_PER_TEXT
    lines.append(
        "  호출당 토큰 어림 (재지 않았습니다. 한글 1자를 "
        f"{TOKENS_PER_CHAR[0]}~{TOKENS_PER_CHAR[1]}토큰으로 본 값):"
    )
    lines.append(
        f"    입력 {in_chars * TOKENS_PER_CHAR[0]:.0f}~{in_chars * TOKENS_PER_CHAR[1]:.0f} · "
        f"출력 {out_chars * TOKENS_PER_CHAR[0] + pairs_per_call * JSON_TOKENS_PER_PAIR:.0f}~"
        f"{out_chars * TOKENS_PER_CHAR[1] + pairs_per_call * JSON_TOKENS_PER_PAIR:.0f} "
        f"(글 {pairs_per_call + 1:.1f}개 × {CHARS_PER_TEXT}자로 가정, 생각 토큰은 빼고)"
    )
    lines.append(f"  {BUDGET_LINE}")
    if args.provider == "anthropic":
        lines.append(
            "  돌리려면 --yes-spend 와 --max-calls N 을 함께 줍니다. --dry-run을 떼기 전에 승인을 받습니다."
        )
    return "\n".join(lines)


# ---------------------------------------------------------------- 돌리기
def generate(
    plan: Plan,
    provider: Provider,
    prompts: PromptSet,
    *,
    out: Path,
    source: str,
    done: set[str],
    eval_key_set: frozenset[str],
    max_calls: int | None,
    only_splits: frozenset[str] | None = None,
    only_groups: frozenset[str] | None = None,
) -> tuple[RunTotals, Counter[str]]:
    totals = RunTotals()
    usage: Counter[str] = Counter()
    failures_in_a_row = 0
    selected = select_groups(plan, only_splits)
    if only_groups is not None:  # 응답 파일에 있는 묶음만 (file)
        selected = tuple(g for g in selected if g.group_id in only_groups)
    pending: list[GroupSpec] = [g for g in selected if g.group_id not in done]
    out.parent.mkdir(parents=True, exist_ok=True)
    started = time.time()

    def report(status: str) -> None:
        write_progress(
            out,
            {
                "status": status,
                "file": out.name,
                "only_splits": sorted(only_splits) if only_splits else None,
                "groups_total": len(selected),
                "groups_done": len(selected) - len(pending) + totals.groups_written,
                "run_calls": totals.calls,
                "run_calls_max": max_calls,
                "run_groups_written": totals.groups_written,
                "run_pairs_written": totals.pairs_written,
                "run_pairs_rejected": totals.pairs_rejected,
                "run_groups_failed": totals.groups_failed,
                "usage": dict(usage),
                "started": started,
                "updated": time.time(),
            },
        )

    report("running")

    with (
        out.open("a", encoding="utf-8", newline="\n") as f,
        rejects_path(out).open("a", encoding="utf-8", newline="\n") as rej,
    ):
        for position, spec in enumerate(pending, start=1):
            if max_calls is not None and totals.calls >= max_calls:
                totals.stopped_by_cap = True
                break
            totals.calls += 1
            try:
                result = provider.generate(spec, system=prompts.system, user=render_user(spec, prompts))
                usage.update(result.usage)
                rows, rejects = build_rows(spec, result.output, source=source, eval_keys=eval_key_set)
            except GenerationError as exc:
                totals.groups_failed += 1
                failures_in_a_row += 1
                rej.write(
                    json.dumps({"group_id": spec.group_id, "reason": str(exc)}, ensure_ascii=False) + "\n"
                )
                rej.flush()
                report("running")
                if failures_in_a_row >= MAX_FAILURES_IN_A_ROW:
                    totals.aborted = True
                    break
                continue
            failures_in_a_row = 0
            # 묶음 하나를 한 번에 쓴다. 중간에 끊겨도 반쯤 쓰인 묶음은 많아야 하나다.
            f.write("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))
            f.flush()
            for item in rejects:
                rej.write(json.dumps(item, ensure_ascii=False) + "\n")
            rej.flush()
            totals.groups_written += 1
            totals.pairs_written += len(rows)
            totals.pairs_rejected += len(rejects)
            report("running")
            if position % 100 == 0:
                print(f"  … {position}/{len(pending)} 묶음")
    report("aborted" if totals.aborted else "stopped_by_cap" if totals.stopped_by_cap else "done")
    return totals, usage


def main(argv: list[str] | None = None) -> int:
    paths.use_utf8_output()
    args = build_parser().parse_args(argv)
    try:
        config = load_config(args.config)
        ratios = parse_ratios(args.split_ratios, config)
        if args.provider == "file" and not args.dry_run:
            problems = file_problems(args)
            if problems:
                print("응답 파일을 읽지 않았습니다. 아래가 빠졌습니다:", file=sys.stderr)
                for problem in problems:
                    print(f"  - {problem}", file=sys.stderr)
                return EXIT_USAGE
        if args.provider == "file" and not args.source_name:
            args.source_name = "unnamed"
        names = source_names(args, config)
        plan = build_plan(
            config, groups=args.groups, seed=args.seed, ratios=ratios, id_prefix=names["id_prefix"]
        )
        prompts = load_prompts(config["prompt_version"])
        only_splits = parse_only_splits(args.only_splits, ratios)
    except (ConfigError, FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return EXIT_USAGE

    source = names["source"]
    default_dir = paths.ARTIFACTS_DIR / "data" / config["version"]
    out: Path = args.out or default_dir / f"{source}-seed{args.seed}.jsonl"
    done = load_done(out) if not args.dry_run else _peek_done(out)

    if args.dry_run:
        sample = plan.groups[:200]
        user_chars = sum(len(render_user(g, prompts)) for g in sample) / len(sample) if sample else 0.0
        print(
            format_plan(
                summarize(plan, done=set(done), only_splits=only_splits),
                args=args,
                out=out,
                prompts=prompts,
                user_chars=user_chars,
            )
        )
        return EXIT_OK

    problems = spend_guard(args, config)
    if problems:
        print("실제 모델을 부르지 않았습니다. 아래가 빠졌습니다:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        print(BUDGET_LINE, file=sys.stderr)
        return EXIT_USAGE

    settings = anthropic_settings(args, config) if args.provider == "anthropic" else None
    if args.provider == "file":
        settings = {"responses": args.responses}
    fingerprint = {
        "config_version": config["version"],
        "config_digest": config_digest(config),
        "prompt_version": prompts.version,
        "prompt_digest": prompts.digest,
        "seed": args.seed,
        "ratios": ratios,
        "provider": args.provider,
        "source": source,
        "model": settings.get("model", args.source_name) if settings else None,
        "effort": settings.get("effort") if settings else None,
    }
    changed = check_meta(out, fingerprint)
    mismatched = check_resume(plan, done, source)
    if changed or mismatched:
        print(
            f"이미 있는 결과({out})와 조건이 달라 이어 만들 수 없습니다. --out을 새로 줍니다.",
            file=sys.stderr,
        )
        for line in changed:
            print(f"  - {line}", file=sys.stderr)
        if mismatched:
            print(f"  - 계획과 다른 묶음 {len(mismatched)}개 (예: {mismatched[:3]})", file=sys.stderr)
        return EXIT_USAGE

    eval_cases = args.eval_cases or paths.DEFAULT_EVAL_CASES
    if eval_cases.is_file():
        eval_key_set = paths.eval_keys(paths.load_eval_originals(eval_cases))
    elif args.eval_cases is not None:
        print(f"평가 사례 파일이 없습니다: {eval_cases}", file=sys.stderr)
        return EXIT_USAGE
    else:
        eval_key_set = frozenset()
        print(
            f"주의: 평가 사례 파일({eval_cases})이 안 보여 겹침 검사 없이 만듭니다. 검사기에서 다시 봅니다."
        )

    if args.out is None:
        paths.artifact_dir("data", config["version"])
    try:
        provider = make_provider(args.provider, settings=settings)
    except ValueError as exc:  # 응답 파일이 깨진 경우 (ResponseFileError)
        print(f"응답 파일 오류: {exc}", file=sys.stderr)
        return EXIT_USAGE
    only_groups = getattr(provider, "group_ids", None) if args.provider == "file" else None
    if only_groups is not None:
        planned = {g.group_id for g in select_groups(plan, only_splits)}
        unknown = sorted(only_groups - planned)
        if unknown:
            print(
                f"주의: 응답 {len(unknown)}개는 이 계획(--groups·--seed·--only-splits)에 "
                f"없는 묶음이라 건너뜁니다 (예: {unknown[:3]})"
            )
    started = datetime.now(UTC).isoformat(timespec="seconds")
    totals, usage = generate(
        plan,
        provider,
        prompts,
        out=out,
        source=source,
        done=set(done),
        eval_key_set=eval_key_set,
        max_calls=args.max_calls,
        only_splits=only_splits,
        only_groups=only_groups,
    )
    write_meta(
        out,
        fingerprint,
        {
            "started": started,
            "groups_requested": args.groups,
            "only_splits": sorted(only_splits) if only_splits else None,
            "calls": totals.calls,
            "groups_written": totals.groups_written,
            "pairs_written": totals.pairs_written,
            "pairs_rejected": totals.pairs_rejected,
            "groups_failed": totals.groups_failed,
            "usage": dict(usage),
            "model_version": provider.model_version,
        },
    )

    skipped = sum(1 for g in plan.groups if g.group_id in done)
    remaining = len(plan.groups) - skipped - totals.groups_written
    print(f"호출 {totals.calls}회 · 쓴 묶음 {totals.groups_written}개 · 쓴 쌍 {totals.pairs_written}개")
    print(f"건너뛴(이미 있던) 묶음 {skipped}개 · 아직 없는 묶음 {remaining}개")
    if only_splits:
        unselected = len(plan.groups) - len(select_groups(plan, only_splits))
        print(f"  (--only-splits {args.only_splits}: 다른 묶음의 초안 {unselected}개는 만들지 않았습니다)")
    print(
        f"버린 쌍 {totals.pairs_rejected}개 · 실패한 묶음 {totals.groups_failed}개 → {rejects_path(out).name}"
    )
    if usage:
        note = " (글자 수로 어림한 값)" if args.provider == "fake" else ""
        print("사용량" + note + ": " + ", ".join(f"{k}={v}" for k, v in sorted(usage.items())))
    print(f"결과: {out}")
    if totals.stopped_by_cap:
        print(f"--max-calls {args.max_calls}에서 멈췄습니다. 같은 명령으로 이어 만듭니다.")
    if totals.aborted:
        print(
            f"잇달아 {MAX_FAILURES_IN_A_ROW}번 실패해 멈췄습니다. {rejects_path(out).name}를 봅니다.",
            file=sys.stderr,
        )
        return EXIT_FAILED
    print(f"검사: python -m data.generate.validate {out}")
    return EXIT_OK


def _peek_done(out: Path) -> dict[str, dict[str, Any]]:
    """dry-run용. 파일을 고쳐 쓰지 않고 이미 만든 묶음만 센다."""
    done: dict[str, dict[str, Any]] = {}
    if not out.is_file():
        return done
    for line in out.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(row, dict) and "group_id" in row:
            done.setdefault(row["group_id"], row)
    return done


if __name__ == "__main__":
    raise SystemExit(main())
