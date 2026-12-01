"""공개 한국어 데이터셋을 `ml/data/raw/<이름>/`에 받고 점검한다.

컨테이너에서 돌린다(호스트 파이썬은 pyarrow를 불러오지 못한다). 저장소 맨 위에서:

    docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py
    docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py klue smilestyle
    docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py --force kor_nli
    docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py --verify-only

받는 방식
- Hugging Face 것은 `datasets.load_dataset`을 쓰지 않고, 허브가 자동으로 바꿔 둔 parquet
  (`refs/convert/parquet` 가지)을 그대로 받는다. `kakaobrain/kor_nli`는 로딩 스크립트 방식이라
  지금의 `datasets`가 읽기를 거부하는데, 이 길은 네 데이터셋에 똑같이 통한다.
- SmileStyle은 GitHub 저장소의 TSV 한 파일을 커밋 sha를 박아서 받는다.
- 로그인 없이 받는다. 토큰을 읽지도 보내지도 않는다.

남기는 것 (전부 git이 무시하는 `raw/` 아래)
- `<config>-<split>.parquet` (SmileStyle은 `smilestyle_dataset.tsv`)
- `manifest.json`: 판(리비전), 파일별 행 수·열 이름. 이 파일과 거기 적힌 파일이 다 있으면 다 받은 것으로 본다.
- `SOURCE.md`: 사람이 읽는 출처·라이선스·받은 날짜·판·행 수·열 이름.
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from common import raw_dataset_dir

HF = "https://huggingface.co"
USER_AGENT = "python-urllib (dataset download)"
TIMEOUT_S = 120
ID_COLUMNS = {"guid", "id", "source"}  # 글이 아니라 식별자인 문자열 열
COMMAND = "docker compose -f ml/docker-compose.yml run --rm train python data/download_public.py"


@dataclass(frozen=True)
class Spec:
    name: str  # raw/ 아래 폴더 이름
    kind: str  # "hf" | "github"
    repo: str
    licence: str
    use: str
    configs: tuple[str, ...] = ()
    files: tuple[str, ...] = ()  # github일 때 받을 파일
    notes: tuple[str, ...] = ()
    # (config, split) → 기대 행 수. 없는 조합은 견주지 않는다.
    expected: dict[tuple[str, str], int] = field(default_factory=dict)

    @property
    def url(self) -> str:
        return f"{HF}/datasets/{self.repo}" if self.kind == "hf" else f"https://github.com/{self.repo}"


SPECS: dict[str, Spec] = {
    s.name: s
    for s in (
        Spec(
            name="klue",
            kind="hf",
            repo="klue/klue",
            licence="CC BY-SA 4.0",
            use="nli = 중간 과제 학습, sts = 정상/위반 쌍을 만들 보조 재료",
            configs=("nli", "sts"),
            expected={
                ("nli", "train"): 24_998,
                ("nli", "validation"): 3_000,
                ("sts", "train"): 11_668,
                ("sts", "validation"): 519,
            },
        ),
        Spec(
            name="kor_nli",
            kind="hf",
            repo="kakaobrain/kor_nli",
            licence="CC BY-SA 4.0",
            use="중간 과제 학습 (KLUE-NLI와 함께)",
            configs=("multi_nli", "snli", "xnli"),
            notes=(
                "영어 MNLI·SNLI를 기계 번역한 것(xnli만 사람이 번역). 번역투와 오역이 섞여 있다.",
                "허브 저장소가 로딩 스크립트 방식이라 자동 변환된 parquet을 받았다.",
            ),
            expected={
                ("multi_nli", "train"): 392_702,
                ("snli", "train"): 550_152,
                ("xnli", "validation"): 2_490,
                ("xnli", "test"): 5_010,
            },
        ),
        Spec(
            name="paws_x_ko",
            kind="hf",
            repo="google-research-datasets/paws-x",
            licence='허브 표기 "other" (데이터 카드의 조건을 쓰기 전에 확인할 것)',
            use="정상/위반 쌍을 만들 보조 재료 (낱말은 거의 같고 뜻이 다른 쌍)",
            configs=("ko",),
            notes=("train은 영어 PAWS를 기계 번역한 것, validation·test는 사람이 번역한 것.",),
            expected={("ko", "train"): 49_401, ("ko", "validation"): 2_000, ("ko", "test"): 2_000},
        ),
        Spec(
            name="kobest_sentineg",
            kind="hf",
            repo="skt/kobest_v1",
            licence="CC BY-SA 4.0",
            use="정상/위반 쌍을 만들 보조 재료 (부정 표현)",
            configs=("sentineg",),
            expected={
                ("sentineg", "train"): 3_649,
                ("sentineg", "validation"): 400,
                ("sentineg", "test"): 397,
                ("sentineg", "test_originated"): 397,
            },
        ),
        Spec(
            name="smilestyle",
            kind="github",
            repo="smilegate-ai/korean_smile_style_dataset",
            licence="CC BY-NC 4.0 (비상업적 이용만)",
            use="정상/위반 쌍을 만들 보조 재료 (같은 뜻, 다른 말투)",
            files=("smilestyle_dataset.tsv",),
            notes=(
                "비상업 라이선스다. 이 데이터로 학습한 모델을 상업적으로 쓰지 않는다.",
                "저장소 README가 스스로 장난감 데이터셋이고 오타가 있다고 밝힌다.",
            ),
        ),
    )
}


# ---------------------------------------------------------------- 받기
def _open(url: str):
    return urllib.request.urlopen(
        urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout=TIMEOUT_S
    )


def get_json(url: str) -> Any:
    with _open(url) as resp:
        return json.load(resp)


def fetch(url: str, dest: Path) -> int:
    """`url`을 `dest`에 받는다. 다 받은 뒤에 이름을 바꿔서 받다 만 파일이 남지 않게 한다."""
    part = dest.with_name(dest.name + ".part")
    size = 0
    with _open(url) as resp, part.open("wb") as out:
        while chunk := resp.read(1 << 20):
            out.write(chunk)
            size += len(chunk)
    part.replace(dest)
    return size


def download_hf(spec: Spec, out_dir: Path) -> dict[str, Any]:
    import pyarrow.parquet as pq

    api = f"{HF}/api/datasets/{spec.repo}"
    revision = get_json(api)["sha"]
    parquet_revision = get_json(f"{api}/revision/{urllib.parse.quote('refs/convert/parquet', safe='')}")[
        "sha"
    ]
    listing = get_json(f"{api}/parquet")  # {config: {split: [url, ...]}}

    files = []
    for config in spec.configs:
        if config not in listing:
            raise RuntimeError(f"{spec.repo}: config {config!r}가 없습니다. 있는 것: {sorted(listing)}")
        for split, urls in listing[config].items():
            dest = out_dir / f"{config}-{split}.parquet"
            if len(urls) == 1:
                fetch(urls[0], dest)
            else:  # 조각이 여럿이면 하나로 합친다
                shards = []
                for i, url in enumerate(urls):
                    shard = out_dir / f"{config}-{split}.shard{i}"
                    fetch(url, shard)
                    shards.append(shard)
                pq.write_table(pq.concat_tables([pq.read_table(s) for s in shards]), dest)
                for shard in shards:
                    shard.unlink()
            meta = pq.ParquetFile(dest)
            files.append(
                {
                    "file": dest.name,
                    "config": config,
                    "split": split,
                    "rows": meta.metadata.num_rows,
                    "columns": meta.schema_arrow.names,
                    "bytes": dest.stat().st_size,
                }
            )
            print(f"  {dest.name}: {meta.metadata.num_rows:,}행")
    return {"revision": revision, "parquet_revision": parquet_revision, "files": files}


def download_github(spec: Spec, out_dir: Path) -> dict[str, Any]:
    revision = get_json(f"https://api.github.com/repos/{spec.repo}/commits?per_page=1")[0]["sha"]
    files = []
    for name in spec.files:
        dest = out_dir / name
        fetch(f"https://raw.githubusercontent.com/{spec.repo}/{revision}/{name}", dest)
        frame = read_tsv(dest)
        files.append(
            {
                "file": name,
                "config": "-",
                "split": "-",
                "rows": len(frame),
                "columns": list(frame.columns),
                "bytes": dest.stat().st_size,
            }
        )
        print(f"  {name}: {len(frame):,}행")
    return {"revision": revision, "files": files}


def read_tsv(path: Path):
    import csv

    import pandas as pd

    # 따옴표를 글자 그대로 읽는다. 대화 문장에 짝이 안 맞는 "가 있으면 행이 합쳐지기 때문이다.
    return pd.read_csv(
        path, sep="\t", dtype=str, quoting=csv.QUOTE_NONE, keep_default_na=False, encoding="utf-8"
    )


def write_source_md(spec: Spec, manifest: dict[str, Any], out_dir: Path) -> None:
    lines = [
        f"# {spec.name}",
        "",
        f"- 출처: {spec.url}",
        f"- 라이선스: {spec.licence}",
        f"- 받은 날짜: {manifest['downloaded']}",
        f"- 판(커밋 sha): `{manifest['revision']}`",
    ]
    if "parquet_revision" in manifest:
        lines.append(f"- 받은 parquet의 판(`refs/convert/parquet`): `{manifest['parquet_revision']}`")
    lines += [f"- 받은 명령: `{COMMAND} {spec.name}`", f"- 쓰임: {spec.use}"]
    lines += [f"- 주의: {note}" for note in spec.notes]
    lines += ["", "| 파일 | config | split | 행 | 열 |", "| --- | --- | --- | ---: | --- |"]
    for f in manifest["files"]:
        columns = ", ".join(f"`{c}`" for c in f["columns"])
        lines.append(f"| `{f['file']}` | {f['config']} | {f['split']} | {f['rows']:,} | {columns} |")
    (out_dir / "SOURCE.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def load_manifest(out_dir: Path) -> dict[str, Any] | None:
    """다 받은 폴더면 manifest를, 아니면 None을 돌려준다."""
    path = out_dir / "manifest.json"
    if not path.is_file() or not (out_dir / "SOURCE.md").is_file():
        return None
    manifest = json.loads(path.read_text(encoding="utf-8"))
    for f in manifest["files"]:
        target = out_dir / f["file"]
        if not target.is_file() or target.stat().st_size != f["bytes"]:
            return None
    return manifest


def download(spec: Spec, force: bool) -> dict[str, Any]:
    out_dir = raw_dataset_dir(spec.name)
    if not force and (manifest := load_manifest(out_dir)) is not None:
        print(f"[{spec.name}] 이미 있습니다 ({manifest['downloaded']}에 받음). 다시 받으려면 --force")
        return manifest
    print(f"[{spec.name}] 받는 중: {spec.url}")
    manifest = download_hf(spec, out_dir) if spec.kind == "hf" else download_github(spec, out_dir)
    manifest = {
        "name": spec.name,
        "url": spec.url,
        "licence": spec.licence,
        "downloaded": date.today().isoformat(),
    } | (manifest)
    write_source_md(spec, manifest, out_dir)
    # manifest는 맨 마지막에 쓴다. 도중에 끊기면 다음에 처음부터 다시 받는다.
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


# ---------------------------------------------------------------- 점검
def class_names(path: Path) -> dict[str, list[str]]:
    """parquet에 적힌 Hugging Face 열 정보에서 분류 라벨 이름을 꺼낸다. 묶음 안의 열은 `a.b`로 잇는다."""
    import pyarrow.parquet as pq

    raw = (pq.read_schema(path).metadata or {}).get(b"huggingface")
    if not raw:
        return {}
    found: dict[str, list[str]] = {}

    def walk(prefix: str, feature: Any) -> None:
        if not isinstance(feature, dict):
            return
        if feature.get("_type") == "ClassLabel":
            found[prefix] = feature["names"]
        elif "_type" not in feature:
            for key, sub in feature.items():
                walk(f"{prefix}.{key}" if prefix else key, sub)

    walk("", json.loads(raw).get("info", {}).get("features", {}))
    return found


def text_columns(frame) -> list[str]:
    return [
        c for c in frame.columns if c not in ID_COLUMNS and frame[c].map(lambda v: isinstance(v, str)).any()
    ]


def length_percentiles(frames: list, columns: list[str]) -> None:
    import numpy as np
    import pandas as pd

    print("  글자 수 (50 / 95 / 99 / 최대):")
    for col in columns:
        lengths = pd.concat([f[col] for f in frames if col in f.columns]).dropna().astype(str).str.len()
        lengths = lengths[lengths > 0].to_numpy()
        if not len(lengths):
            continue
        p50, p95, p99 = np.percentile(lengths, [50, 95, 99])
        print(f"    {col}: {p50:.0f} / {p95:.0f} / {p99:.0f} / {lengths.max()}")


def text_health(frame, columns: list[str]) -> str:
    parts = []
    for col in columns:
        nulls = int(frame[col].isna().sum())
        as_text = frame[col].dropna().astype(str)
        empty = int((as_text.str.strip() == "").sum())
        broken = int(as_text.str.contains("�", regex=False).sum())
        parts.append(f"{col}: 없음 {nulls}, 빈 글 {empty}, 깨진 글자 {broken}")
    return " | ".join(parts)


def show_samples(frame, n: int = 3) -> None:
    for record in frame.head(n).to_dict(orient="records"):
        print("    " + json.dumps(record, ensure_ascii=False, default=str))


def verify_hf(spec: Spec, manifest: dict[str, Any], out_dir: Path) -> bool:
    import pandas as pd

    ok = True
    for config in spec.configs:
        print(f"\n--- {spec.name} / {config}")
        frames = []
        columns: list[str] = []
        for f in (f for f in manifest["files"] if f["config"] == config):
            path = out_dir / f["file"]
            frame = pd.read_parquet(path)
            names = class_names(path)
            # 묶음 열(예: KLUE-STS의 labels)은 `labels.label`처럼 펼친다
            for col in [c for c in frame.columns if frame[c].map(lambda v: isinstance(v, dict)).all()]:
                flat = pd.json_normalize(frame[col].tolist()).add_prefix(f"{col}.")
                frame = pd.concat([frame.drop(columns=[col]), flat], axis=1)
            columns = text_columns(frame)
            frames.append(frame)

            want = spec.expected.get((config, f["split"]))
            if want is None:
                verdict = "기대값 없음"
            elif want == len(frame):
                verdict = "일치"
            else:
                verdict, ok = f"불일치(기대 {want:,})", False
            print(f"  [{f['split']}] {len(frame):,}행 — {verdict}")
            print(f"    열: {list(frame.columns)}")
            print(f"    {text_health(frame, columns)}")
            print(f"    글이 전부 같은 행(중복): {int(frame.duplicated(subset=columns).sum())}")
            for col, labels in names.items():
                if col not in frame.columns:
                    continue
                counts = Counter(frame[col].tolist())
                shown = {
                    (labels[k] if 0 <= k < len(labels) else f"({k})"): v for k, v in sorted(counts.items())
                }
                print(f"    라벨 {col}: {shown}")
            for col in (
                c for c in frame.columns if c not in names and c not in columns and c not in ID_COLUMNS
            ):
                series = frame[col]
                if series.nunique() <= 10:
                    print(f"    값 {col}: {dict(sorted(Counter(series.tolist()).items()))}")
                else:
                    print(f"    값 {col}: 최소 {series.min()}, 평균 {series.mean():.2f}, 최대 {series.max()}")
        length_percentiles(frames, columns)
        print("  견본 3행 (첫 split):")
        show_samples(frames[0])
    return ok


def verify_smilestyle(spec: Spec, manifest: dict[str, Any], out_dir: Path) -> bool:
    import pandas as pd

    path = out_dir / manifest["files"][0]["file"]
    frame = read_tsv(path)
    print(f"\n--- {spec.name}")
    raw_lines = sum(1 for _ in path.open(encoding="utf-8", newline=""))
    print(f"  {len(frame):,}행 (파일의 줄 수 {raw_lines:,}, 머리글 포함)")
    print(f"  열(말투) {len(frame.columns)}개: {list(frame.columns)}")
    filled = frame.apply(lambda col: col.str.strip() != "")
    print("  말투별 채워진 행:", {col: int(filled[col].sum()) for col in frame.columns})
    if {"formal", "informal"} <= set(frame.columns):
        print(
            f"  formal과 informal이 둘 다 채워진 행: {int((filled['formal'] & filled['informal']).sum()):,}"
        )
    print(f"  말투가 2개 이상 채워진 행: {int((filled.sum(axis=1) >= 2).sum()):,}")
    blank = int((filled.sum(axis=1) == 0).sum())
    print(f"  전부 빈 행: {blank}, 완전히 같은 행(중복, 빈 행 포함): {int(frame.duplicated().sum())}")
    broken = int(frame.apply(lambda col: col.str.contains("�", regex=False)).to_numpy().sum())
    print(f"  깨진 글자가 든 칸: {broken}")
    everything = pd.DataFrame({"모든 말투": frame.to_numpy().ravel()})
    length_percentiles([frame, everything], ["formal", "informal", "모든 말투"])
    print("  견본 3행 (채워진 칸만):")
    for record in frame.head(3).to_dict(orient="records"):
        print("    " + json.dumps({k: v for k, v in record.items() if v.strip()}, ensure_ascii=False))
    return True


def verify(spec: Spec) -> bool:
    out_dir = raw_dataset_dir(spec.name)
    manifest = load_manifest(out_dir)
    if manifest is None:
        print(f"\n--- {spec.name}: 받은 것이 없거나 덜 받았습니다")
        return False
    print(f"\n=== {spec.name} — {manifest['licence']} — 판 {manifest['revision'][:12]}")
    return (
        verify_hf(spec, manifest, out_dir)
        if spec.kind == "hf"
        else verify_smilestyle(spec, manifest, out_dir)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="공개 한국어 데이터셋을 ml/data/raw/에 받고 점검한다")
    parser.add_argument("names", nargs="*", metavar="이름", help=f"받을 것 (기본: 전부). {', '.join(SPECS)}")
    parser.add_argument("--force", action="store_true", help="이미 있어도 다시 받는다")
    parser.add_argument("--verify-only", action="store_true", help="받지 않고 이미 받은 것만 점검한다")
    parser.add_argument("--no-verify", action="store_true", help="받기만 하고 점검은 건너뛴다")
    args = parser.parse_args()

    if unknown := [n for n in args.names if n not in SPECS]:
        parser.error(f"모르는 이름: {unknown}. 고를 수 있는 것: {list(SPECS)}")
    specs = [SPECS[n] for n in (args.names or SPECS)]

    if not args.verify_only:
        for spec in specs:
            download(spec, args.force)
    if args.no_verify:
        return 0

    results = {spec.name: verify(spec) for spec in specs}
    total = sum(p.stat().st_size for s in specs for p in raw_dataset_dir(s.name).iterdir() if p.is_file())
    print(f"\n합계 {total / 2**20:.1f}MB")
    for name, passed in results.items():
        print(f"  {name}: {'정상' if passed else '확인 필요 (행 수가 다르거나 받은 것이 없음)'}")
    return 0 if all(results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
