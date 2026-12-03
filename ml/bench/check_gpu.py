"""GPU 학습 환경 점검: 장치 인식 → 행렬 연산 → 작은 모델 학습(혼합 정밀도) → 메모리."""

from __future__ import annotations

import sys
import time

import torch


def main() -> int:
    print(
        f"torch {torch.__version__} | CUDA 빌드 {torch.version.cuda} | cuDNN {torch.backends.cudnn.version()}"
    )
    if not torch.cuda.is_available():
        print("실패: CUDA를 쓸 수 없습니다 (--gpus all / 드라이버 확인)")
        return 1
    dev = torch.device("cuda")
    props = torch.cuda.get_device_properties(0)
    print(
        f"장치: {props.name} | VRAM {props.total_memory / 2**30:.1f}GB | "
        f"capability {torch.cuda.get_device_capability(0)}"
    )
    print(f"이 빌드가 지원하는 아키텍처: {torch.cuda.get_arch_list()}")

    # 1. 행렬 곱 — CPU 결과와 견준다
    a = torch.randn(4096, 4096)
    b = torch.randn(4096, 4096)
    t = time.perf_counter()
    cpu = a @ b
    cpu_s = time.perf_counter() - t
    ag, bg = a.to(dev), b.to(dev)
    torch.cuda.synchronize()
    t = time.perf_counter()
    gpu = ag @ bg
    torch.cuda.synchronize()
    gpu_s = time.perf_counter() - t
    err = (gpu.cpu() - cpu).abs().max().item()
    print(f"행렬 곱 4096²: CPU {cpu_s * 1000:.0f}ms / GPU {gpu_s * 1000:.1f}ms / 최대 오차 {err:.2e}")
    if err > 1e-1:
        print("실패: GPU 결과가 CPU와 다릅니다")
        return 1

    # 2. 작은 모델을 혼합 정밀도로 학습 — 손실이 내려가는지
    torch.manual_seed(0)
    model = torch.nn.Sequential(
        torch.nn.Linear(512, 2048),
        torch.nn.GELU(),
        torch.nn.Linear(2048, 2048),
        torch.nn.GELU(),
        torch.nn.Linear(2048, 10),
    ).to(dev)
    opt = torch.optim.AdamW(model.parameters(), lr=1e-3)
    scaler = torch.amp.GradScaler("cuda")
    x = torch.randn(8192, 512, device=dev)
    y = (x[:, :10].argmax(dim=1)).long()
    first = last = 0.0
    t = time.perf_counter()
    for step in range(200):
        with torch.autocast("cuda", dtype=torch.float16):
            loss = torch.nn.functional.cross_entropy(model(x), y)
        opt.zero_grad(set_to_none=True)
        scaler.scale(loss).backward()
        scaler.step(opt)
        scaler.update()
        if step == 0:
            first = loss.item()
        last = loss.item()
    torch.cuda.synchronize()
    print(f"학습 200스텝(AMP): 손실 {first:.3f} → {last:.3f} / {time.perf_counter() - t:.1f}초")
    if not last < first * 0.5:
        print("실패: 손실이 내려가지 않았습니다")
        return 1

    # 3. DataLoader 워커 (공유 메모리)
    ds = torch.utils.data.TensorDataset(torch.randn(20000, 512), torch.randint(0, 10, (20000,)))
    n = sum(
        len(xb) for xb, _ in torch.utils.data.DataLoader(ds, batch_size=256, num_workers=4, pin_memory=True)
    )
    print(f"DataLoader 워커 4개: {n}건 읽음")

    free, total = torch.cuda.mem_get_info()
    print(
        f"VRAM 여유 {free / 2**30:.1f}GB / {total / 2**30:.1f}GB "
        f"(최대 할당 {torch.cuda.max_memory_allocated() / 2**30:.2f}GB)"
    )
    print("정상: GPU 학습 환경이 동작합니다")
    return 0


if __name__ == "__main__":
    sys.exit(main())
