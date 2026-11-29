"""학습·측정 스크립트가 같이 쓰는 것: 경로, 시드, 그리고 이 PC에서 걸려 넘어진 두 가지.

컨테이너 안에서는 `ml/`이 `/work`이고 `PYTHONPATH=/work`라서 어느 폴더의 스크립트든
`from common import ...`로 가져온다.

torch는 함수 안에서만 불러온다. 호스트(torch를 못 쓰는 PC)에서도 경로 상수는 쓸 수 있다.

두 함정의 출처: docs/design/ml-judge-bench-2026-11-25.md "재다가 걸려 넘어진 것들".
"""

from __future__ import annotations

import os
import random
from collections.abc import MutableMapping
from pathlib import Path
from typing import Any

# ---------------------------------------------------------------- 경로
ML_ROOT = Path(__file__).resolve().parent  # 컨테이너 안에서는 /work
DATA_DIR = ML_ROOT / "data"
RAW_DATA_DIR = DATA_DIR / "raw"  # 내려받은 공개 데이터셋 (git이 무시)
ARTIFACTS_DIR = ML_ROOT / "artifacts"  # 모델 파일, 학습 기록 (git이 무시)

GPU_RESERVE_GB = 0.5  # 메모리 상한을 걸 때 비워 두는 양


def raw_dataset_dir(name: str) -> Path:
    """공개 데이터셋 하나가 들어갈 폴더(`data/raw/<name>`)를 만들어 돌려준다."""
    path = RAW_DATA_DIR / name
    path.mkdir(parents=True, exist_ok=True)
    return path


def artifact_dir(*parts: str) -> Path:
    """결과물 폴더(`artifacts/<parts...>`)를 만들어 돌려준다."""
    path = ARTIFACTS_DIR.joinpath(*parts)
    path.mkdir(parents=True, exist_ok=True)
    return path


# ---------------------------------------------------------------- 시드
def set_seed(seed: int) -> None:
    """파이썬·numpy·torch(CPU와 GPU)의 난수를 같은 시드로 맞춘다."""
    import numpy as np
    import torch

    os.environ["PYTHONHASHSEED"] = str(seed)  # 이 프로세스가 띄우는 자식에게만 적용된다
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)


# ---------------------------------------------------------------- 함정 1: 문장 번호
def uses_token_type_ids(config: Any) -> bool:
    """모델이 문장 번호(token_type_ids)를 받는지. 번호 종류가 둘 이상일 때만 참이다.

    토크나이저는 첫 문장에 0, 둘째 문장에 1을 붙여 주는데 RoBERTa는 0 하나만 안다
    (`type_vocab_size=1`). 그대로 넘기면 GPU에서 `device-side assert`로 멈춘다.
    ModernBERT(A.X Encoder)와 KF-DeBERTa는 이 설정이 없거나 0이라 마찬가지로 넘기지 않는다.

    `config`는 `AutoConfig.from_pretrained(...)` 또는 `model.config`.
    쓰는 법: `tokenizer(..., return_token_type_ids=uses_token_type_ids(config))`
    """
    return (getattr(config, "type_vocab_size", 0) or 0) >= 2


def drop_token_type_ids(encoding: MutableMapping[str, Any], config: Any) -> MutableMapping[str, Any]:
    """모델이 문장 번호를 받지 않으면 토크나이저 결과에서 그 값을 뺀다(받은 것을 고쳐 돌려준다)."""
    if not uses_token_type_ids(config):
        encoding.pop("token_type_ids", None)
    return encoding


# ---------------------------------------------------------------- 함정 2: GPU 메모리 상한
def cap_gpu_memory(reserve_gb: float = GPU_RESERVE_GB) -> float:
    """이 프로세스가 쓸 GPU 메모리에 상한(지금 비어 있는 양 − reserve_gb)을 건다.

    Windows에서는 GPU 전용 메모리가 다 차도 오류가 나지 않고 일반 메모리(공유 메모리)로
    조용히 넘겨 쓴다. 멈추지는 않지만 수십 배 느려진다. 상한을 걸면 넘치는 순간
    `torch.OutOfMemoryError`가 난다. 모델을 GPU에 올리기 전에 한 번 부른다.

    돌려주는 값은 건 상한(GB). GPU가 없으면 아무것도 하지 않고 0.0을 돌려준다.
    """
    import torch

    if not torch.cuda.is_available():
        return 0.0
    free, total = torch.cuda.mem_get_info()
    cap = free - reserve_gb * 2**30
    if cap <= 0:
        raise RuntimeError(f"GPU 메모리 여유가 {free / 2**30:.1f}GB뿐이라 상한을 걸 수 없습니다")
    torch.cuda.set_per_process_memory_fraction(cap / total)
    return cap / 2**30
