"""미세조정한 모델로 판정한다. `train.py`가 저장한 폴더(`…/model`)를 읽는다.

torch·transformers는 쓸 때에야 불러온다. 호스트에서는 `fit_within`만 쓸 수 있다.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from . import LABELS

DEFAULT_MAX_LEN = 256


def fit_within(lengths: Sequence[int], max_len: int) -> list[int]:
    """토큰 수가 max_len 이하인 자리 번호. 넘는 쌍은 자르지 않고 판정에서 뺀다.

    잘린 채 판정하면 뒤쪽의 위반을 놓치고도 정상이라고 답하기 때문이다.
    """
    return [i for i, n in enumerate(lengths) if n <= max_len]


class FinetunedJudge:
    """`judge(원문, 고친 문장) → {라벨: 점수}`. 너무 긴 쌍은 None."""

    def __init__(self, model_dir: Path, *, device: str | None = None, batch: int = 64) -> None:
        import torch
        from common import uses_token_type_ids
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self.dir = Path(model_dir)
        info = self._read_info(self.dir)
        self.max_len = int(info.get("max_len", DEFAULT_MAX_LEN))
        self.version = str(info.get("version", f"judge:{self.dir.parent.name}"))
        self.device = torch.device(device or ("cuda" if torch.cuda.is_available() else "cpu"))
        self.batch = batch
        self.tokenizer = AutoTokenizer.from_pretrained(self.dir)
        self.model = AutoModelForSequenceClassification.from_pretrained(self.dir).float().to(self.device)
        self.model.eval()
        saved = [self.model.config.id2label[i] for i in range(self.model.config.num_labels)]
        if tuple(saved) != LABELS:
            raise ValueError(f"모델의 라벨 순서가 다릅니다: {saved}")
        self.use_types = uses_token_type_ids(self.model.config)

    @staticmethod
    def _read_info(model_dir: Path) -> dict[str, Any]:
        try:
            return json.loads((model_dir / "judge.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def score_pairs(self, pairs: Sequence[tuple[str, str]]) -> list[dict[str, float] | None]:
        """쌍마다 점수. 순서는 받은 그대로이고, 토큰이 max_len을 넘는 쌍의 자리는 None이다."""
        import torch

        enc = self.tokenizer(
            [o for o, _ in pairs],
            [r for _, r in pairs],
            return_token_type_ids=self.use_types,
            return_attention_mask=False,
        )
        ids = enc["input_ids"]
        types = enc["token_type_ids"] if self.use_types else None
        out: list[dict[str, float] | None] = [None] * len(pairs)
        # 긴 것부터 묶으면 채우는 자리가 줄어든다
        order = sorted(fit_within([len(x) for x in ids], self.max_len), key=lambda i: -len(ids[i]))
        pad = self.tokenizer.pad_token_id
        with torch.inference_mode():
            for start in range(0, len(order), self.batch):
                rows = order[start : start + self.batch]
                width = max(len(ids[i]) for i in rows)
                batch = {
                    "input_ids": torch.tensor([ids[i] + [pad] * (width - len(ids[i])) for i in rows]),
                    "attention_mask": torch.tensor(
                        [[1] * len(ids[i]) + [0] * (width - len(ids[i])) for i in rows]
                    ),
                }
                if types is not None:
                    batch["token_type_ids"] = torch.tensor(
                        [types[i] + [0] * (width - len(types[i])) for i in rows]
                    )
                logits = self.model(**{k: v.to(self.device) for k, v in batch.items()}).logits
                for i, scores in zip(rows, torch.sigmoid(logits.float()).cpu().tolist(), strict=True):
                    out[i] = dict(zip(LABELS, scores, strict=True))
        return out

    def judge(self, original: str, rewritten: str) -> dict[str, float] | None:
        return self.score_pairs([(original, rewritten)])[0]
