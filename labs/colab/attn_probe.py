"""Which SDPA backend a T4 can actually run at 8k-12k tokens, and what each one costs.

    python labs/colab/attn_probe.py            # on the GPU host, ~1 min

Measured on 5 Nov 2026 (Tesla T4, torch 2.11.0+cu130): `forced flash` fails, `forced
mem_efficient` works at 8192 with head_dim 128, and a plain causal call costs 0.12 GiB. That is
why the trainer asks SDPA for the efficient kernel by name instead of letting it choose.
"""

from __future__ import annotations


def one(name: str, seq: int, fn) -> None:
    import torch

    torch.cuda.empty_cache()
    torch.cuda.reset_peak_memory_stats()
    try:
        out = fn()
        peak = torch.cuda.max_memory_allocated() / 2**30
        print(f"{name:24s} seq {seq:6d}  peak {peak:6.2f} GiB  out {tuple(out.shape)}", flush=True)
    except Exception as exc:
        print(f"{name:24s} seq {seq:6d}  FAILED {type(exc).__name__}: {str(exc)[:110]}", flush=True)


def main() -> int:
    import torch
    import torch.nn.functional as F

    if not torch.cuda.is_available():
        print("no cuda")
        return 1
    print("gpu", torch.cuda.get_device_name(0), "torch", torch.__version__)
    heads, kv_heads, dim = 16, 4, 128
    for seq in (4096, 8192, 10240):
        q = torch.randn(1, heads, seq, dim, device="cuda", dtype=torch.float16)
        k = torch.randn(1, kv_heads, seq, dim, device="cuda", dtype=torch.float16)
        v = torch.randn(1, kv_heads, seq, dim, device="cuda", dtype=torch.float16)
        one(
            "sdpa plain causal",
            seq,
            lambda q=q, k=k, v=v: F.scaled_dot_product_attention(
                q, k.repeat_interleave(4, dim=1), v.repeat_interleave(4, dim=1), is_causal=True
            ),
        )
        one(
            "sdpa enable_gqa",
            seq,
            lambda q=q, k=k, v=v: F.scaled_dot_product_attention(
                q, k, v, is_causal=True, enable_gqa=True
            ),
        )
        del q, k, v

    from torch.nn.attention import SDPBackend, sdpa_kernel

    seq = 8192
    q = torch.randn(1, heads, seq, dim, device="cuda", dtype=torch.float16)
    for name, backend in (
        ("flash", SDPBackend.FLASH_ATTENTION),
        ("mem_efficient", SDPBackend.EFFICIENT_ATTENTION),
        ("math", SDPBackend.MATH),
    ):
        try:
            with sdpa_kernel(backend):
                F.scaled_dot_product_attention(q, q, q, is_causal=True)
            print(f"forced {name}: ok", flush=True)
        except Exception as exc:
            print(f"forced {name}: {type(exc).__name__}: {str(exc)[:90]}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
