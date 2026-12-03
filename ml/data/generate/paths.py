"""경로. `ml/common.py`의 경로 도우미를 가져오고, 평가 사례 파일을 찾는다.

`ml/`에서 `python -m data.generate`로 돌리든 저장소 맨 위에서 `python -m ml.data.generate`로 돌리든
`common`을 찾도록 `ml/`을 `sys.path`에 넣는다.
"""

from __future__ import annotations

import csv
import sys
from pathlib import Path

ML_ROOT = Path(__file__).resolve().parents[2]
if str(ML_ROOT) not in sys.path:
    sys.path.insert(0, str(ML_ROOT))

from common import ARTIFACTS_DIR, artifact_dir  # noqa: E402, F401

from .schema import text_key  # noqa: E402

CONFIGS_DIR = ML_ROOT / "configs"
DEFAULT_CONFIG = CONFIGS_DIR / "datagen-v1.json"
# 컨테이너는 ml/만 /work로 붙이므로 그 안에서는 이 파일이 안 보인다. 그때는 --eval-cases로 넘긴다.
DEFAULT_EVAL_CASES = ML_ROOT.parent / "evals" / "eval_cases.csv"


def load_eval_originals(path: Path) -> list[str]:
    """평가 사례의 원문(`original_text` 열). 학습 데이터에 들어가면 안 되는 문장들이다."""
    with Path(path).open(encoding="utf-8-sig", newline="") as f:
        return [row["original_text"] for row in csv.DictReader(f) if row.get("original_text")]


def eval_keys(originals: list[str]) -> frozenset[str]:
    return frozenset(key for key in (text_key(t) for t in originals) if key)


def use_utf8_output() -> None:
    """Windows에서 출력을 파일이나 파이프로 넘기면 cp949가 되어 한글이 깨진다. UTF-8로 고정한다."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")
