"""판정 데이터(JSONL) 읽기. 학습과 평가가 같이 쓴다. 표준 라이브러리만 쓴다.

한 줄의 모양은 docs/design/ml-judge-design-2026-11-25.md "한 줄의 모양".
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from . import LABELS

SPLITS = ("train", "validation", "test")
REQUIRED = ("pair_id", "group_id", "original", "rewritten", "labels", "split")


def load_pairs(path: Path) -> list[dict[str, Any]]:
    """JSONL을 읽어 줄마다 모양을 확인한다. 어긋난 줄이 있으면 멈춘다(조용히 버리지 않는다)."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    with open(path, encoding="utf-8") as f:
        for number, line in enumerate(f, start=1):
            if not line.strip():
                continue
            row = json.loads(line)
            missing = [k for k in REQUIRED if k not in row]
            if missing:
                raise ValueError(f"{path.name} {number}번째 줄: 빠진 항목 {missing}")
            if sorted(row["labels"]) != sorted(LABELS):
                raise ValueError(f"{path.name} {number}번째 줄: 라벨이 {list(LABELS)}와 다릅니다")
            if row["split"] not in SPLITS:
                raise ValueError(f"{path.name} {number}번째 줄: 모르는 묶음 {row['split']!r}")
            if row["pair_id"] in seen:
                raise ValueError(f"{path.name} {number}번째 줄: pair_id가 겹칩니다 ({row['pair_id']})")
            seen.add(row["pair_id"])
            rows.append(row)
    return rows


def label_vector(row: dict[str, Any]) -> list[float]:
    """라벨을 LABELS 순서의 0/1 값으로."""
    return [1.0 if row["labels"][name] else 0.0 for name in LABELS]


def is_normal(row: dict[str, Any]) -> bool:
    """네 라벨이 모두 꺼진 쌍(뜻이 그대로인 쌍)."""
    return not any(row["labels"].values())


def split_rows(rows: Iterable[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    out: dict[str, list[dict[str, Any]]] = {name: [] for name in SPLITS}
    for row in rows:
        out[row["split"]].append(row)
    return out


def leaked_groups(by_split: dict[str, list[dict[str, Any]]]) -> list[str]:
    """두 묶음 이상에 걸친 group_id. 같은 초안이 학습과 시험에 함께 있으면 점수가 부풀려진다."""
    owner: dict[str, str] = {}
    leaked: set[str] = set()
    for name, rows in by_split.items():
        for row in rows:
            if owner.setdefault(row["group_id"], name) != name:
                leaked.add(row["group_id"])
    return sorted(leaked)


def pos_weights(rows: Sequence[dict[str, Any]], cap: float = 10.0) -> list[float]:
    """라벨마다 (꺼진 쌍 수 / 켜진 쌍 수). 드문 라벨의 손실을 키운다. 1 이상 cap 이하로 자른다.

    켜진 쌍이 하나도 없는 라벨은 가중치를 정할 수 없으므로 멈춘다.
    """
    weights = []
    for name in LABELS:
        on = sum(1 for row in rows if row["labels"][name])
        if on == 0:
            raise ValueError(f"학습 묶음에 {name}이 켜진 쌍이 없습니다")
        weights.append(min(max((len(rows) - on) / on, 1.0), cap))
    return weights


def file_sha256(path: Path) -> str:
    """데이터 파일의 해시. 결과표에 함께 적어 어느 파일로 잰 점수인지 남긴다."""
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()
