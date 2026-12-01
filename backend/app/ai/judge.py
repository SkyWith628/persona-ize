"""의미 보존 판정 모델 (ml/ 에서 학습). 규칙 검증을 통과한 결과를 한 번 더 본다.

규칙(`validation.py`)은 날짜·수량·부정처럼 글자로 잡히는 것을 본다. 판정 모델은 원문과 고친 문장을 함께
읽고 네 가지를 점수로 낸다 — 사실이 바뀜, 부정이 뒤집힘, 약속이 바뀜, 사실이 덧붙음. 점수가 문턱을
넘은 라벨이 있으면 "뜻이 달라졌을 수 있다"로 본다. 쓰는 곳은 `workflow.py`의 validate 단계 하나다.
걸리면 어느 문장 때문인지도 찾는다(문장을 하나씩 빼고 다시 판정) — 다시 쓸 때 고칠 곳을 알려 주기 위해서다.

모델 폴더는 `ml/export_judge.py`가 만든다(`config.json`·가중치·토크나이저 + `judge.json`). 저장소에는
넣지 않는다(가중치 570MB) — `JUDGE_MODEL_DIR`로 위치를 준다. `judge.json`의 `threshold`는 학습 평가에서
검증 묶음의 정상 쌍으로 오탐률 1%에 맞춘 값이다.

torch·transformers는 모델을 읽을 때만 불러온다. 판정기를 켜지 않은 서버와 테스트는 올리지 않는다.
"""

from __future__ import annotations

import json
import re
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

LABELS = ("fact_changed", "negation_flipped", "commitment_changed", "fact_added")
# 재생성 피드백과 경고에 쓰는 말. 모델의 판단이므로 "~수 있습니다"로 적는다
LABEL_NOTES = {
    "fact_changed": "날짜·시각·수량·사람이 원문과 달라졌을 수 있습니다",
    "negation_flipped": "부정이나 가능·불가의 방향이 원문과 달라졌을 수 있습니다",
    "commitment_changed": "약속의 세기나 주체가 원문과 달라졌을 수 있습니다",
    "fact_added": "원문에 없던 사실·사유·약속이 덧붙었을 수 있습니다",
}


@dataclass(frozen=True)
class JudgeFlag:
    """문턱을 넘은 라벨 하나. `sentence`는 그 판정을 만든 문장(찾았을 때만)."""

    label: str
    score: float
    sentence: str | None = None


class MeaningJudge(Protocol):
    """`assess(원문, 고친 문장)` → 문턱을 넘은 라벨들(LABELS 순서). 없으면 빈 목록."""

    version: str

    def assess(self, original: str, rewritten: str) -> list[JudgeFlag]: ...


def flag_notes(flags: list[JudgeFlag]) -> str:
    """판정들을 사람이 읽는 한 줄로. 문장을 짚었으면 함께 적는다 — 다시 쓸 때 어디를 고칠지 알 수 있게."""
    parts = []
    for flag in flags:
        note = LABEL_NOTES[flag.label]
        parts.append(f'{note} — 문제로 본 문장: "{flag.sentence}"' if flag.sentence else note)
    return "; ".join(parts)


# 문장 끝: 마침표·물음표·느낌표·물결·말줄임 뒤의 공백, 또는 줄바꿈.
# 숫자 사이의 점("3.5")은 뒤에 공백이 없어 안 걸린다
_SENTENCE_END = re.compile(r"(?<=[.!?~…])[ \t]+|\n+")
_HAS_WORD = re.compile(r"[가-힣A-Za-z0-9]{2}")


def split_sentences(text: str) -> list[str]:
    """글을 문장으로 나눈다. 이모지·웃음 표시만 있는 조각은 앞 문장에 붙인다."""
    parts: list[str] = []
    for piece in _SENTENCE_END.split(text.strip()):
        piece = piece.strip()
        if not piece:
            continue
        if parts and not _HAS_WORD.search(piece):
            parts[-1] = f"{parts[-1]} {piece}"
        else:
            parts.append(piece)
    return parts


def strip_address(text: str, address_term: str | None, draft_text: str) -> str:
    """설정이 준 호칭을 고친 문장에서 뗀다 — 판정 모델에 넘기기 전에만 쓴다.

    워크플로는 호칭이 설정에서 왔다는 것을 알지만 판정 모델은 원문과 고친 문장만 본다. 그대로 넘기면
    "원문에 없던 사람"으로 읽을 수 있다. 원문에도 있는 호칭은 그대로 둔다(뗄 이유가 없다).
    """
    term = (address_term or "").strip()
    if not term or term in draft_text:
        return text
    stripped = re.sub(rf"{re.escape(term)}[,!~]?\s*", "", text, count=1).strip()
    return stripped or text


def read_judge_info(model_dir: Path) -> dict:
    """`judge.json`. 없거나 문턱이 없으면 쓸 수 없는 폴더다(문턱 없이 0.5로 돌리면 오탐률이 달라진다)."""
    path = model_dir / "judge.json"
    try:
        info = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"판정 모델 폴더에 judge.json이 없거나 읽을 수 없습니다: {model_dir}") from exc
    if tuple(info.get("labels", ())) != LABELS:
        raise ValueError(f"판정 모델의 라벨이 다릅니다: {info.get('labels')}")
    if not isinstance(info.get("threshold"), int | float) or not 0 < info["threshold"] < 1:
        raise ValueError(
            "judge.json에 threshold(0과 1 사이)가 없습니다. ml/export_judge.py로 만든 폴더를 씁니다"
        )
    return info


class TransformersJudge:
    """저장된 미세조정 모델로 판정한다. CPU에서 쌍 하나에 수백 ms.

    한 번에 한 요청만 모델을 돈다(잠금). 토큰이 `max_len`을 넘는 쌍은 자르지 않고 판정하지 않는다 —
    학습 때 본 적 없는 길이이고, 잘라서 본 결과는 믿을 수 없다. 그때는 빈 목록(규칙 검증 결과를 따른다).
    """

    MAX_ATTRIBUTION_SENTENCES = 8  # 이보다 긴 글은 문장을 짚지 않는다(추론이 그만큼 늘어난다)

    def __init__(self, model_dir: str | Path, *, threshold: float | None = None) -> None:
        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        self._dir = Path(model_dir)
        info = read_judge_info(self._dir)
        self.threshold = float(threshold if threshold is not None else info["threshold"])
        self.max_len = int(info.get("max_len", 256))
        self.version = str(info.get("version", f"judge:{self._dir.name}"))
        self._torch = torch
        self._tokenizer = AutoTokenizer.from_pretrained(self._dir)
        self._model = AutoModelForSequenceClassification.from_pretrained(self._dir).float().eval()
        self._use_types = "token_type_ids" in self._tokenizer.model_input_names
        self._lock = threading.Lock()
        self.scores("내일 보낼게", "내일 보내겠습니다.")  # 첫 추론은 1초쯤 걸린다. 시작할 때 한 번 치른다

    def scores(self, original: str, rewritten: str) -> dict[str, float] | None:
        """라벨별 점수. 너무 긴 쌍은 None."""
        enc = self._tokenizer(original, rewritten, return_tensors="pt", return_token_type_ids=self._use_types)
        if enc["input_ids"].shape[1] > self.max_len:
            return None
        with self._lock, self._torch.inference_mode():
            logits = self._model(**enc).logits[0]
        return dict(zip(LABELS, self._torch.sigmoid(logits).tolist(), strict=True))

    def assess(self, original: str, rewritten: str) -> list[JudgeFlag]:
        scores = self.scores(original, rewritten)
        if scores is None:
            return []
        return [
            JudgeFlag(name, round(scores[name], 4), self._culprit(original, rewritten, name))
            for name in LABELS
            if scores[name] > self.threshold
        ]

    def _culprit(self, original: str, rewritten: str, label: str) -> str | None:
        """빼면 그 라벨의 점수가 문턱 아래로 내려가는 문장. 그런 문장이 하나일 때만 돌려준다.

        문장을 하나씩 빼고 다시 판정한다(문장 수만큼 추론이 더 든다 — 걸렸을 때만 한다). 문장이 하나뿐이거나
        어느 문장을 빼도 그대로이거나 둘 이상이 해당하면 짚지 않는다.
        """
        sentences = split_sentences(rewritten)
        if not 2 <= len(sentences) <= self.MAX_ATTRIBUTION_SENTENCES:
            return None
        cleared = []
        for index, sentence in enumerate(sentences):
            rest = " ".join(sentences[:index] + sentences[index + 1 :])
            scores = self.scores(original, rest)
            if scores is not None and scores[label] <= self.threshold:
                cleared.append(sentence)
        return cleared[0] if len(cleared) == 1 else None
