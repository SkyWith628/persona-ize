"""의미 보존 판정 모델의 합성 학습 데이터 생성기.

설계: docs/design/ml-judge-design-2026-11-25.md "판정하는 것", "데이터".

    python -m data.generate --provider fake --groups 100 --seed 42 --dry-run   # ml/ 에서
    python -m data.generate.validate <jsonl>

실제 모델(`--provider anthropic`)은 `--yes-spend`와 `--max-calls`가 둘 다 있어야 돈다.
표준 라이브러리만 쓴다. `anthropic`·`pydantic`은 실제 프로바이더를 만들 때만 불러온다.
"""
