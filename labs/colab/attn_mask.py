"""What mask LFM3 hands to `scaled_dot_product_attention`.

    python labs/colab/attn_mask.py            # on the GPU host, ~2 min

Measured on 5 Nov 2026: `full_attention` layers call SDPA with `is_causal=True` and no mask;
`sliding_attention` layers pass a dense bool `(1, 1, S, S)` mask. Both are cheap in themselves -
the 3.5 GiB came from `enable_gqa`, which the memory-efficient kernel does not support, so SDPA
fell back to math. The trainer expands the KV heads itself and keeps the fast kernel.
"""

from __future__ import annotations

from typing import Any


def main() -> int:
    import torch
    import torch.nn.functional as F
    from transformers import AutoModelForCausalLM

    seen: list[str] = []
    original = F.scaled_dot_product_attention

    def spy(query: Any, key: Any, value: Any, *args: Any, **kw: Any) -> Any:
        gqa = kw.get("enable_gqa", False)
        mask = kw.get("attn_mask")
        entry = (
            f"q {tuple(query.shape)} kv {tuple(key.shape)} {query.dtype} "
            f"gqa {gqa} causal {kw.get('is_causal')} "
            f"mask {'none' if mask is None else f'{tuple(mask.shape)} {mask.dtype}'}"
        )
        if entry not in seen:
            seen.append(entry)
        return original(query, key, value, *args, **kw)

    F.scaled_dot_product_attention = spy
    model = AutoModelForCausalLM.from_pretrained(
        "LiquidAI/LFM3-1.7B", dtype=torch.float16, device_map={"": 0}, trust_remote_code=True
    ).eval()
    print("attn implementation:", model.config._attn_implementation, flush=True)
    print("sliding window:", model.config.sliding_window, flush=True)
    ids = torch.randint(0, 1000, (1, 2048), device="cuda")
    with torch.no_grad():
        model(input_ids=ids)
    for entry in seen:
        print("  ", entry, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
