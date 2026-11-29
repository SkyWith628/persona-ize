# GPU 학습용 이미지. CUDA 런타임은 PyTorch 휠에 들어 있어 nvidia/cuda 베이스가 필요 없다.
# 호스트 드라이버(610.88, CUDA 13.3)가 cu132 휠보다 새 버전이어야 한다.
FROM python:3.12-slim

ENV PIP_NO_CACHE_DIR=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    HF_HOME=/cache/huggingface

RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && rm -rf /var/lib/apt/lists/*

# persona-ize 백엔드와 같은 PyTorch 버전(2.15.0)의 CUDA 13.2 빌드
RUN pip install torch==2.15.0 --index-url https://download.pytorch.org/whl/cu132

COPY requirements.txt /tmp/requirements.txt
RUN pip install -r /tmp/requirements.txt

WORKDIR /work
CMD ["python", "bench/check_gpu.py"]
