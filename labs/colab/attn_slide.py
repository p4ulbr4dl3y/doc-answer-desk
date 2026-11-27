"""What the sliding-window bool mask costs in backward, per SDPA backend.

    python labs/colab/attn_slide.py            # on the GPU host, ~1 min

Measured on 5 Nov 2026 (Tesla T4): at 7680 tokens the efficient kernel needs 0.47 GiB and the
math backend asks for 3.52 GiB - the allocation that killed the 7680 probe. The mask is not the
problem; the backend is. The trainer forces the efficient kernel for this reason.
"""

from __future__ import annotations

from contextlib import nullcontext

WINDOW = 256


def case(seq: int, backend_name: str | None) -> None:
    import torch
    from torch.nn.attention import SDPBackend, sdpa_kernel

    backends = {
        "default": None,
        "efficient": SDPBackend.EFFICIENT_ATTENTION,
        "math": SDPBackend.MATH,
    }
    q = torch.randn(1, 16, seq, 128, device="cuda", dtype=torch.float16, requires_grad=True)
    k = torch.randn(1, 16, seq, 128, device="cuda", dtype=torch.float16, requires_grad=True)
    v = torch.randn(1, 16, seq, 128, device="cuda", dtype=torch.float16, requires_grad=True)
    idx = torch.arange(seq, device="cuda")
    mask = ((idx[:, None] >= idx[None, :]) & (idx[:, None] - idx[None, :] < WINDOW))[None, None]

    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    chosen = backends[backend_name] if backend_name else None
    try:
        with sdpa_kernel(chosen) if chosen is not None else nullcontext():
            out = torch.nn.functional.scaled_dot_product_attention(q, k, v, attn_mask=mask)
        out.sum().backward()
        peak = torch.cuda.max_memory_allocated() / 2**30
        print(f"seq {seq:5d} {backend_name or 'default':9s} ok    peak {peak:5.2f} GiB", flush=True)
    except Exception as exc:
        print(f"seq {seq:5d} {backend_name or 'default':9s} {type(exc).__name__}: {str(exc)[:70]}")
    del q, k, v, mask, idx
    torch.cuda.empty_cache()


def main() -> int:
    import torch

    if not torch.cuda.is_available():
        print("no cuda")
        return 1
    for seq in (4096, 7680):
        for backend in ("default", "efficient", "math"):
            case(seq, backend)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
