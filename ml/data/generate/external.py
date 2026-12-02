"""다른 회사 모델로 같은 합성 쌍 만들기: 요청 파일 내보내기 → (사람이 다른 모델에 붙여넣기) → 되가져오기.

Claude로 만든 판정 데이터와 **같은 계획(시드·상황 틀·망가뜨릴 종류)과 같은 프롬프트**를 다른 모델에 주고,
돌아온 답을 같은 `build_rows`로 줄로 바꾼다. 바뀌는 것은 만든 모델 하나뿐이라, 판정 모델이 "Claude가 만든
문장의 버릇"을 외운 것인지를 볼 수 있다. 쓰는 법은 docs/guides/external-model-data.md.

    # ml/ 에서. 모델을 부르지 않는다. 표준 라이브러리만 쓴다
    python -m data.generate.external export --config configs/datagen-v2.json --groups 2000 --seed 42 \
        --only-splits test --sample 60 --batch 10 --out-dir artifacts/external/datagen-v2-test60
    python -m data.generate.external import --manifest artifacts/external/datagen-v2-test60/manifest.json \
        --responses artifacts/external/datagen-v2-test60/responses-gpt --tag gpt --model "<모델 이름>"

- `export`는 요청 파일(`batch-01.md` …)과 `manifest.json`을 쓴다. 요청 파일 하나를 통째로 다른 모델의
  대화창에 붙여넣고, 답(JSON)을 `responses-<tag>/batch-01.json`처럼 저장한다.
- `import`는 `manifest.json`으로 계획을 다시 만들어(같은 설정·시드면 같은 계획) 답을 맞춰 넣는다.
  계획과 다른 정답을 낸 쌍은 버리고 이유를 `.rejects.jsonl`에 남긴다(Claude 생성과 같은 규칙).
- 줄의 `group_id`는 `x<tag>-<번호>`다. 번호가 같으면 Claude 파일(`syn2-<번호>`)과 같은 요청이다.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import paths
from .plan import (
    ConfigError,
    GroupSpec,
    build_plan,
    config_digest,
    load_config,
    parse_only_splits,
    parse_ratios,
    select_groups,
)
from .prompt import PromptSet, load_prompts, render_user
from .schema import GenerationError, build_rows, group_output_from_mapping

EXIT_OK, EXIT_FAILED, EXIT_USAGE = 0, 1, 2
MANIFEST_VERSION = 1
TAG_PATTERN = re.compile(r"^[a-z0-9]{1,12}$")
_FENCE = re.compile(r"```(?:json)?\s*(.*?)```", re.DOTALL)

OUTPUT_FORMAT = """\
# 답하는 형식 (이 요청 파일에만 붙는 안내)

아래 [요청]마다 위 규칙대로 만들고, **JSON 배열 하나만** 답합니다. 설명이나 인사는 쓰지 않습니다.
배열의 원소 하나가 요청 하나이고, 요청 순서대로 씁니다. 원소의 모양:

```json
{
  "request_id": "요청 머리에 적힌 번호 그대로 (예: r-000123)",
  "draft": "초안",
  "faithful": "뜻을 그대로 둔 채 고친 문장",
  "restyled": "많이 달라졌는데 뜻은 같은 문장. 요청의 [restyled]가 '만들지 않는다'면 null",
  "corrupted": [
    {
      "slot": 1,
      "subtype": "요청이 준 subtype 그대로",
      "rewritten": "지정된 한 군데만 뜻이 달라진 문장",
      "labels": {"fact_changed": false, "negation_flipped": false,
                 "commitment_changed": false, "fact_added": false}
    }
  ]
}
```

- `labels`의 네 값은 모두 true/false로 씁니다. 당신이 쓴 문장이 실제로 해당하는 것을 적습니다.
- 요청끼리는 서로 관계가 없습니다. 앞 요청의 이름·날짜·물건을 다음 요청에 다시 쓰지 않습니다.
"""


# ---------------------------------------------------------------- 공통
def request_id(spec: GroupSpec) -> str:
    return f"r-{spec.index:06d}"


def sample_groups(groups: tuple[GroupSpec, ...], sample: int | None) -> list[GroupSpec]:
    """고르게 띄엄띄엄 고른다(앞쪽만 고르면 상황 틀이 몰린다). 난수를 쓰지 않아 언제나 같다."""
    if sample is None or sample >= len(groups):
        return list(groups)
    if sample < 1:
        raise ConfigError("--sample은 1 이상이어야 합니다")
    step = len(groups) / sample
    return [groups[int(i * step)] for i in range(sample)]


def render_batch(specs: list[GroupSpec], prompts: PromptSet, *, number: int, total: int) -> str:
    parts = [
        f"<!-- persona-ize 합성 쌍 요청 {number}/{total} · 프롬프트 {prompts.version} -->",
        prompts.system,
        "",
        OUTPUT_FORMAT,
    ]
    for spec in specs:
        parts.append(f"# [요청] {request_id(spec)}\n\n{render_user(spec, prompts)}\n")
    return "\n".join(parts).rstrip() + "\n"


def _plan_from(manifest_or_args: dict[str, Any], *, id_prefix: str):
    config = load_config(paths.ML_ROOT / manifest_or_args["config"])
    ratios = parse_ratios(manifest_or_args.get("split_ratios"), config)
    plan = build_plan(
        config,
        groups=manifest_or_args["groups"],
        seed=manifest_or_args["seed"],
        ratios=ratios,
        id_prefix=id_prefix,
    )
    only = parse_only_splits(manifest_or_args.get("only_splits"), ratios)
    return config, plan, only


def _config_arg(path: Path) -> str:
    """manifest에는 ml/ 기준 상대 경로로 적는다(다른 PC에서도 같은 파일을 찾게)."""
    resolved = path if path.is_absolute() else (Path.cwd() / path)
    try:
        return resolved.resolve().relative_to(paths.ML_ROOT).as_posix()
    except ValueError as exc:
        raise ConfigError(f"설정 파일은 ml/ 안에 있어야 합니다: {path}") from exc


# ---------------------------------------------------------------- 내보내기
def export(args: argparse.Namespace) -> int:
    try:
        source = {
            "config": _config_arg(args.config),
            "groups": args.groups,
            "seed": args.seed,
            "split_ratios": args.split_ratios,
            "only_splits": args.only_splits,
        }
        config, plan, only = _plan_from(source, id_prefix="r")
        prompts = load_prompts(config["prompt_version"])
        chosen = sample_groups(select_groups(plan, only), args.sample)
    except (ConfigError, FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
        print(f"설정 오류: {exc}", file=sys.stderr)
        return EXIT_USAGE
    if args.batch < 1:
        print("--batch는 1 이상이어야 합니다", file=sys.stderr)
        return EXIT_USAGE

    out: Path = args.out_dir
    manifest_file = out / "manifest.json"
    if manifest_file.exists() and not args.overwrite:
        print(f"이미 있습니다: {manifest_file} (--overwrite로 덮어씁니다)", file=sys.stderr)
        return EXIT_USAGE
    out.mkdir(parents=True, exist_ok=True)
    for old in out.glob("batch-*.md"):
        old.unlink()

    batches = [chosen[i : i + args.batch] for i in range(0, len(chosen), args.batch)]
    width = max(2, len(str(len(batches))))
    files = []
    for number, specs in enumerate(batches, start=1):
        name = f"batch-{number:0{width}d}.md"
        text = render_batch(specs, prompts, number=number, total=len(batches))
        (out / name).write_text(text, encoding="utf-8", newline="\n")
        files.append({"file": name, "requests": [request_id(s) for s in specs]})

    pairs = sum(s.pair_count for s in chosen)
    manifest = {
        "manifest_version": MANIFEST_VERSION,
        **source,
        "config_version": config["version"],
        "config_digest": config_digest(config),
        "prompt_version": prompts.version,
        "prompt_digest": prompts.digest,
        "sample": args.sample,
        "batch": args.batch,
        "indices": [s.index for s in chosen],
        "batches": files,
        "pairs_planned": pairs,
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    manifest_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    splits = Counter(s.split for s in chosen)
    subtypes = Counter(c.subtype for s in chosen for c in s.corruptions)
    print(f"요청 {len(chosen)}개 → 파일 {len(batches)}개 ({out})")
    print(f"  묶음: {dict(splits)} · 계획한 쌍 {pairs}개")
    print("  위반 종류: " + ", ".join(f"{k} {v}" for k, v in sorted(subtypes.items())))
    print("다음: 파일 하나를 통째로 다른 모델에 붙여넣고, 답을 responses-<tag>/batch-NN.json으로 저장합니다.")
    return EXIT_OK


# ---------------------------------------------------------------- 답 읽기
def parse_response_text(text: str) -> list[dict[str, Any]]:
    """모델의 답에서 요청별 객체를 꺼낸다. 코드 블록·앞뒤 설명·JSONL·{"results": [...]}를 받아 준다."""
    candidates = [m.group(1) for m in _FENCE.finditer(text)] or [text]
    items: list[dict[str, Any]] = []
    for chunk in candidates:
        chunk = chunk.strip()
        if not chunk:
            continue
        data = _loads_loose(chunk)
        if data is None:
            continue
        if isinstance(data, dict):
            data = data.get("results", data.get("items", [data]))
        if isinstance(data, list):
            items.extend(x for x in data if isinstance(x, dict))
    return items


def _loads_loose(chunk: str) -> Any:
    try:
        return json.loads(chunk)
    except json.JSONDecodeError:
        pass
    start = min((i for i in (chunk.find("["), chunk.find("{")) if i >= 0), default=-1)
    if start >= 0:
        end = max(chunk.rfind("]"), chunk.rfind("}"))
        try:
            return json.loads(chunk[start : end + 1])
        except json.JSONDecodeError:
            pass
    rows = []
    for line in chunk.splitlines():
        line = line.strip().rstrip(",")
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            return None
    return rows or None


def read_responses(folder: Path) -> tuple[dict[int, dict[str, Any]], list[str]]:
    """답 폴더의 모든 .json·.txt·.md에서 요청 번호 → 객체. 같은 번호가 두 번이면 뒤의 것을 쓰고 알린다."""
    found: dict[int, dict[str, Any]] = {}
    notes: list[str] = []
    files = sorted(p for p in folder.iterdir() if p.suffix.lower() in {".json", ".jsonl", ".txt", ".md"})
    if not files:
        notes.append(f"답 파일이 없습니다: {folder}")
    for path in files:
        items = parse_response_text(path.read_text(encoding="utf-8-sig"))
        if not items:
            notes.append(f"{path.name}: JSON을 찾지 못했습니다")
        for item in items:
            match = re.search(r"(\d+)", str(item.get("request_id", "")))
            if not match:
                notes.append(f"{path.name}: request_id가 없는 원소가 있습니다")
                continue
            index = int(match.group(1))
            if index in found:
                notes.append(f"{path.name}: r-{index:06d}가 두 번 나와 뒤의 것을 씁니다")
            found[index] = item
    return found, notes


# ---------------------------------------------------------------- 되가져오기
def import_(args: argparse.Namespace) -> int:
    if not TAG_PATTERN.match(args.tag):
        print("--tag는 영어 소문자·숫자 1~12자입니다 (예: gpt, gemini)", file=sys.stderr)
        return EXIT_USAGE
    try:
        manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
        config, plan, _ = _plan_from(manifest, id_prefix=f"x{args.tag}")
        prompts = load_prompts(config["prompt_version"])
    except (ConfigError, FileNotFoundError, KeyError, json.JSONDecodeError) as exc:
        print(f"manifest·설정 오류: {exc}", file=sys.stderr)
        return EXIT_USAGE
    changed = [
        name
        for name, now in (("config_digest", config_digest(config)), ("prompt_digest", prompts.digest))
        if manifest.get(name) != now
    ]
    if changed:
        print(
            f"요청 파일을 만든 뒤 설정·프롬프트가 바뀌었습니다({', '.join(changed)}). 다시 export합니다.",
            file=sys.stderr,
        )
        return EXIT_USAGE

    responses = args.responses or args.manifest.parent / f"responses-{args.tag}"
    if not responses.is_dir():
        print(f"답 폴더가 없습니다: {responses}", file=sys.stderr)
        return EXIT_USAGE
    answers, notes = read_responses(responses)

    eval_cases = args.eval_cases or paths.DEFAULT_EVAL_CASES
    eval_key_set = (
        paths.eval_keys(paths.load_eval_originals(eval_cases)) if eval_cases.is_file() else frozenset()
    )
    source = f"external-{args.tag}"
    out: Path = args.out or args.manifest.parent / f"{source}-seed{manifest['seed']}.jsonl"
    if out.exists() and not args.overwrite:
        print(f"이미 있습니다: {out} (--overwrite로 덮어씁니다)", file=sys.stderr)
        return EXIT_USAGE

    by_index = {g.index: g for g in plan.groups}
    wanted = [by_index[i] for i in manifest["indices"]]
    rows: list[dict[str, Any]] = []
    rejects: list[dict[str, Any]] = []
    missing: list[str] = []
    failed = 0
    for spec in wanted:
        answer = answers.pop(spec.index, None)
        if answer is None:
            missing.append(request_id(spec))
            continue
        try:
            output = group_output_from_mapping(answer)
            got, dropped = build_rows(spec, output, source=source, eval_keys=eval_key_set)
        except GenerationError as exc:
            failed += 1
            rejects.append({"group_id": spec.group_id, "reason": str(exc)})
            continue
        rows.extend(got)
        rejects.extend(dropped)
    extra = sorted(answers)

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n"
    )
    rej_path = out.with_name(out.name + ".rejects.jsonl")
    rej_path.write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rejects), encoding="utf-8", newline="\n"
    )
    meta = {
        "source": source,
        "model": args.model,
        "how": args.how,
        "manifest": str(args.manifest),
        "config_version": manifest["config_version"],
        "prompt_version": manifest["prompt_version"],
        "seed": manifest["seed"],
        "requests": len(wanted),
        "answered": len(wanted) - len(missing),
        "groups_failed": failed,
        "pairs_written": len(rows),
        "pairs_planned": manifest.get("pairs_planned"),
        "pairs_rejected": len(rejects) - failed,
        "missing": missing,
        "unexpected_requests": [f"r-{i:06d}" for i in extra],
        "imported": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    out.with_name(out.name + ".meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    for note in notes:
        print(f"주의: {note}")
    print(f"요청 {len(wanted)}개 중 답 {meta['answered']}개 · 통째로 버린 묶음 {failed}개")
    print(
        f"쓴 쌍 {len(rows)}개 / 계획 {meta['pairs_planned']}개 · "
        f"버린 쌍 {meta['pairs_rejected']}개 → {rej_path.name}"
    )
    if missing:
        print(f"답이 없는 요청 {len(missing)}개 (예: {missing[:5]})")
    if extra:
        print(f"요청에 없던 번호 {len(extra)}개는 버렸습니다")
    print(f"결과: {out}")
    print(f"검사: python -m data.generate.validate {out}")
    return EXIT_OK if rows else EXIT_FAILED


# ---------------------------------------------------------------- CLI
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="data.generate.external", description="다른 모델로 같은 합성 쌍 만들기")
    sub = p.add_subparsers(dest="command", required=True)

    e = sub.add_parser("export", help="요청 파일과 manifest.json을 쓴다 (모델 호출 없음)")
    e.add_argument("--config", type=Path, default=paths.CONFIGS_DIR / "datagen-v2.json")
    e.add_argument("--groups", type=int, required=True, help="계획의 전체 묶음 수 (Claude 생성 때와 같게)")
    e.add_argument("--seed", type=int, default=42)
    e.add_argument("--split-ratios", default=None)
    e.add_argument("--only-splits", default="test", help="이 묶음에서만 고른다 (기본 test)")
    e.add_argument("--sample", type=int, default=None, help="고를 요청 수. 비우면 고른 묶음 전부")
    e.add_argument("--batch", type=int, default=10, help="요청 파일 하나에 넣을 요청 수")
    e.add_argument("--out-dir", type=Path, required=True)
    e.add_argument("--overwrite", action="store_true")
    e.set_defaults(func=export)

    i = sub.add_parser("import", help="다른 모델의 답을 판정 데이터 JSONL로 바꾼다 (모델 호출 없음)")
    i.add_argument("--manifest", type=Path, required=True)
    i.add_argument("--tag", required=True, help="만든 모델을 가리키는 짧은 이름 (예: gpt, gemini)")
    i.add_argument("--model", required=True, help="정확한 모델 이름 (기록용)")
    i.add_argument("--how", default="", help="어떻게 만들었나 (예: 웹 대화창, API 온도 1.0) — 기록용")
    i.add_argument("--responses", type=Path, default=None, help="답 폴더 (기본: manifest 옆 responses-<tag>)")
    i.add_argument("--out", type=Path, default=None)
    i.add_argument("--eval-cases", type=Path, default=None, help="평가 사례 CSV (기본: evals/eval_cases.csv)")
    i.add_argument("--overwrite", action="store_true")
    i.set_defaults(func=import_)
    return p


def main(argv: list[str] | None = None) -> int:
    paths.use_utf8_output()
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
