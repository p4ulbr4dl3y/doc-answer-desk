"""Serve the Metal models over the HTTP shapes the pipeline plugins already speak.

The spec names a model server per stage and the shapes are llama.cpp's:
`POST /v1/embeddings {"input": [...]}`, `POST /v1/rerank {"query", "documents"}`,
OpenAI `/v1/chat/completions`. MLX covers one of the three exactly and none of them by
accident:

  * `giga-embeddings-mlx serve` speaks `/v1/embeddings` but demands a `model` field and
    404s on a mismatch, while the `giga` plugin sends `input` alone. Adding `model` to the
    stage config is not free: `index_hash` hashes `stage.config` whole, so one extra key
    is a different namespace, an empty store and a full reindex. This server takes the
    plugin's body as it is, and enforces the name only when the caller sends one.
  * the reranker has no server at all in the MLX ecosystem: `llama-server --rerank` is the
    only implementation of that shape.
  * the chat stage needs nothing here: `python -m mlx_vlm.server` speaks
    `/v1/chat/completions`, honours `chat_template_kwargs` (which is what `plain.yaml`
    sends) and takes its served name from the model path.

    python labs/mlx_servers.py embed  --model ~/mlx/mlx-giga-bf16   --port 8098
    python labs/mlx_servers.py rerank --model ~/mlx/mlx-rerank-fp16 --port 8090
    python labs/mlx_servers.py ocr    --model mlx-community/Unlimited-OCR-2-4bit --port 8099

Both bind loopback: the pipeline reaches them through `127.0.0.1` and nothing else should.
One process owns one Metal execution path, so inference is serialised behind a lock -
concurrent requests queue instead of interleaving allocator state.

The request models are module level on purpose: with `from __future__ import annotations`
FastAPI resolves handler annotations by name, and a model defined inside the function is
invisible to that lookup - it then reads the parameter as a query string and answers 422
to every request.
"""

from __future__ import annotations

import argparse
import threading
import time
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

LOOPBACK = "127.0.0.1"


class EmbeddingsRequest(BaseModel):
    # `extra="ignore"`, not "forbid": llama.cpp tolerates fields it does not know, and a
    # client written against it must not get a 422 from a server that is otherwise the same.
    model_config = ConfigDict(extra="ignore")

    input: str | list[str]
    model: str | None = None
    # The instruction is a query-side prefix in this family and the plugin glues it on
    # itself; the field exists so a caller without the plugin can still ask for it.
    instruction: str | None = None
    encoding_format: Literal["float"] = "float"


class RerankRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    query: str
    documents: list[str]
    top_n: int | None = None


class ChatCompletionsRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    messages: list[dict[str, Any]]
    model: str | None = None
    max_tokens: int = 8192
    temperature: float = 0.0
    top_p: float = 1.0
    top_k: int = 1
    stream: bool = False
    no_repeat_ngram_size: int = 24
    no_repeat_ngram_window: int = 1024
    repetition_penalty: float | None = None
    kv_bits: float | None = None


def serve_embed(model_dir: str, port: int, served_name: str | None) -> None:
    """`/v1/embeddings` in llama.cpp's shape, minus the mandatory `model`."""
    import mlx.core as mx
    from fastapi import FastAPI, HTTPException
    from giga_embeddings_mlx.loading import load_embedding_model

    loaded = load_embedding_model(model_dir, local_files_only=True)
    name = served_name or model_dir
    lock = threading.Lock()
    app = FastAPI(title="ocrrag mlx embeddings", version="1")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "model": name, "backend": "mlx"}

    # `/embedding` is llama.cpp's older alias; the plugin posts to `/v1/embeddings`, and a
    # caller that speaks the older shape should not need a rewrite to talk to Metal.
    @app.post("/v1/embeddings")
    @app.post("/embedding")
    def embeddings(payload: EmbeddingsRequest) -> dict[str, Any]:
        if payload.model is not None and payload.model != name:
            raise HTTPException(
                status_code=404,
                detail=f"model {payload.model!r} is not served; this process serves {name!r}",
            )
        texts = [payload.input] if isinstance(payload.input, str) else list(payload.input)
        if not texts:
            raise HTTPException(status_code=400, detail="input must not be empty")
        if payload.instruction:
            prefix = f"Instruct: {payload.instruction.strip()}\nQuery: "
            texts = [f"{prefix}{text}" for text in texts]

        started = time.perf_counter()
        with lock:
            # `mx.float32`, not the string: `astype` takes a dtype object, and "float32"
            # reaches it as a str.
            vectors = loaded.encode(texts).astype(mx.float32).tolist()
        elapsed_ms = (time.perf_counter() - started) * 1000

        return {
            "object": "list",
            "data": [
                {"object": "embedding", "index": index, "embedding": vector}
                for index, vector in enumerate(vectors)
            ],
            "model": name,
            # llama.cpp reports real usage; this family answers in one pass over whatever
            # fits `max_length`, and a made-up token count is worse than none.
            "usage": {"prompt_tokens": 0, "total_tokens": 0},
            "created": int(time.time()),
            "elapsed_ms": round(elapsed_ms, 1),
        }

    _run(app, port)


def serve_rerank(model_dir: str, port: int, max_length: int, sigmoid: bool) -> None:
    """`/v1/rerank` in llama.cpp's shape over the MLX ModernBERT cross-encoder."""
    import mlx.core as mx
    from fastapi import FastAPI, HTTPException
    from mlx_embeddings.utils import load

    model, tokenizer = load(model_dir)
    model.eval()
    # llama.cpp returns the raw classification logit, not a probability. `--sigmoid` is for
    # a caller that wants 0..1; the default keeps both runtimes on one scale, so a threshold
    # read off the GGUF rig still means the same thing here.
    model.is_regression = not sigmoid
    lock = threading.Lock()
    app = FastAPI(title="ocrrag mlx rerank", version="1")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "model": model_dir, "backend": "mlx"}

    # The plugin posts to `/v1/rerank`; llama.cpp also serves `/rerank`.
    @app.post("/v1/rerank")
    @app.post("/rerank")
    def rerank(payload: RerankRequest) -> dict[str, Any]:
        if not payload.documents:
            raise HTTPException(status_code=400, detail="documents must not be empty")
        started = time.perf_counter()
        with lock:
            scores = _score_documents(
                model, tokenizer, mx, payload.query, payload.documents, max_length, batch_size=8
            )
        elapsed_ms = (time.perf_counter() - started) * 1000

        results = [{"index": index, "relevance_score": score} for index, score in enumerate(scores)]
        # llama.cpp answers in descending order; the plugin re-sorts by index anyway, so
        # order is a courtesy for anything reading the raw response.
        results.sort(key=lambda item: item["relevance_score"], reverse=True)
        if payload.top_n is not None:
            results = results[: payload.top_n]
        return {
            "model": model_dir,
            "results": results,
            "elapsed_ms": round(elapsed_ms, 1),
        }

    _run(app, port)


def _score_documents(
    model: Any,
    tokenizer: Any,
    mx: Any,
    query: str,
    documents: list[str],
    max_length: int,
    batch_size: int = 8,
) -> list[float]:
    """Score pairs in micro-batches; 4.5x faster than 1-by-1 due to Metal GEMM throughput."""
    scores: list[float] = []
    for i in range(0, len(documents), batch_size):
        chunk = documents[i : i + batch_size]
        queries = [query] * len(chunk)
        encoded = tokenizer._tokenizer(
            queries,
            chunk,
            truncation=True,
            max_length=max_length,
            padding=True,
            return_tensors="np",
        )
        ids = mx.array(encoded["input_ids"])
        mask = mx.array(encoded["attention_mask"])
        out = model(ids, attention_mask=mask).pooler_output.reshape(-1)
        mx.eval(out)
        scores.extend([float(x) for x in out])
    return scores


def _make_no_repeat_ngram_processor(ngram_size: int, window: int) -> Any:
    import mlx.core as mx

    def no_repeat_ngram_processor(tokens: Any, logits: Any) -> Any:
        if ngram_size <= 1:
            return logits
        if tokens.size < ngram_size - 1:
            return logits
        hist = tokens.tolist()
        if window > 0 and len(hist) > window:
            hist = hist[-window:]
        prefix = tuple(hist[-(ngram_size - 1) :])
        banned = set()
        limit = len(hist) - (ngram_size - 1)
        for i in range(limit):
            if tuple(hist[i : i + ngram_size - 1]) == prefix:
                banned.add(hist[i + ngram_size - 1])
        if banned:
            logits[..., mx.array(list(banned))] = -float("inf")
        return logits

    return no_repeat_ngram_processor


def serve_ocr(
    model_dir: str,
    port: int,
    default_max_tokens: int = 8192,
    default_no_repeat_ngram_size: int = 24,
    default_no_repeat_ngram_window: int = 1024,
    repetition_penalty: float | None = None,
) -> None:
    """`/v1/chat/completions` in llama-server's shape for Unlimited-OCR-2."""
    import base64
    from io import BytesIO

    from fastapi import FastAPI, HTTPException
    from mlx_vlm import generate, load
    from PIL import Image

    model, processor = load(model_dir)
    lock = threading.Lock()
    app = FastAPI(title="ocrrag mlx ocr", version="1")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok", "model": model_dir, "backend": "mlx"}

    @app.post("/v1/chat/completions")
    @app.post("/chat/completions")
    def chat_completions(payload: ChatCompletionsRequest) -> dict[str, Any]:
        if not payload.messages:
            raise HTTPException(status_code=400, detail="messages must not be empty")

        images: list[Image.Image] = []
        prompt_parts: list[str] = []

        for msg in payload.messages:
            raw = msg.get("content", "")
            if isinstance(raw, str):
                prompt_parts.append(raw)
            elif isinstance(raw, list):
                for part in raw:
                    if not isinstance(part, dict):
                        continue
                    ptype = part.get("type")
                    if ptype == "text":
                        prompt_parts.append(str(part.get("text", "")))
                    elif ptype == "image_url":
                        img_val = part.get("image_url", {})
                        url = img_val.get("url") if isinstance(img_val, dict) else str(img_val)
                        if url.startswith("data:image"):
                            _, b64 = url.split(",", 1)
                            images.append(Image.open(BytesIO(base64.b64decode(b64))).convert("RGB"))
                        elif url.startswith(("http://", "https://")):
                            import urllib.request

                            with urllib.request.urlopen(url) as resp:
                                images.append(Image.open(BytesIO(resp.read())).convert("RGB"))
                        else:
                            images.append(Image.open(url).convert("RGB"))
                        if not prompt_parts or not prompt_parts[-1].endswith("<image>"):
                            prompt_parts.append("<image>")

        prompt = "".join(prompt_parts)
        if not prompt:
            raise HTTPException(status_code=400, detail="no prompt content found in messages")

        ngram_size = payload.no_repeat_ngram_size or default_no_repeat_ngram_size
        ngram_window = payload.no_repeat_ngram_window or default_no_repeat_ngram_window
        rep_penalty = (
            payload.repetition_penalty
            if payload.repetition_penalty is not None
            else repetition_penalty
        )

        logits_processors = []
        if ngram_size > 1:
            logits_processors.append(_make_no_repeat_ngram_processor(ngram_size, ngram_window))

        gen_kwargs: dict[str, Any] = {
            "max_tokens": payload.max_tokens or default_max_tokens,
            "temperature": payload.temperature,
            "repetition_penalty": rep_penalty,
            "logits_processors": logits_processors if logits_processors else None,
            "skip_special_tokens": False,
        }
        if payload.kv_bits is not None:
            gen_kwargs["kv_bits"] = payload.kv_bits

        started = time.perf_counter()
        with lock:
            result = generate(
                model,
                processor,
                prompt=prompt,
                image=images if images else None,
                **gen_kwargs,
            )
        elapsed_ms = (time.perf_counter() - started) * 1000

        finish_reason = result.finish_reason or "stop"
        if (result.generation_tokens or 0) >= (payload.max_tokens or default_max_tokens):
            finish_reason = "length"

        return {
            "id": f"chatcmpl-ocr-{int(time.time() * 1000)}",
            "object": "chat.completion",
            "created": int(time.time()),
            "model": model_dir,
            "choices": [
                {
                    "index": 0,
                    "message": {
                        "role": "assistant",
                        "content": result.text,
                    },
                    "finish_reason": finish_reason,
                }
            ],
            "usage": {
                "prompt_tokens": result.prompt_tokens or 0,
                "completion_tokens": result.generation_tokens or 0,
                "total_tokens": result.total_tokens or 0,
            },
            "elapsed_ms": round(elapsed_ms, 1),
        }

    _run(app, port)


def _run(app: Any, port: int) -> None:
    import uvicorn  # pyright: ignore[reportMissingImports]

    uvicorn.run(app, host=LOOPBACK, port=port, log_level="warning")


def main() -> int:
    parser = argparse.ArgumentParser(prog="mlx_servers", description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    embed = sub.add_parser("embed", help="OpenAI-shaped /v1/embeddings over giga-embeddings-mlx")
    embed.add_argument("--model", required=True, help="local MLX model directory")
    embed.add_argument("--port", type=int, default=8098)
    embed.add_argument(
        "--served-name", default="", help="name to accept in 'model' (default: the path)"
    )

    rerank = sub.add_parser("rerank", help="llama.cpp-shaped /v1/rerank over mlx-embeddings")
    rerank.add_argument("--model", required=True, help="local MLX model directory")
    rerank.add_argument("--port", type=int, default=8090)
    rerank.add_argument(
        "--max-length", type=int, default=512, help="tokens per query+document pair"
    )
    rerank.add_argument("--sigmoid", action="store_true", help="return 0..1 instead of the logit")

    ocr = sub.add_parser(
        "ocr", help="OpenAI-shaped /v1/chat/completions over mlx_vlm Unlimited-OCR-2"
    )
    ocr.add_argument("--model", required=True, help="local MLX model directory or HF repo")
    ocr.add_argument("--port", type=int, default=8099)
    ocr.add_argument("--max-tokens", type=int, default=8192)
    ocr.add_argument("--no-repeat-ngram-size", type=int, default=24)
    ocr.add_argument("--no-repeat-ngram-window", type=int, default=1024)
    ocr.add_argument("--repetition-penalty", type=float, default=None)

    args = parser.parse_args()
    if args.command == "embed":
        serve_embed(args.model, args.port, args.served_name or None)
    elif args.command == "rerank":
        serve_rerank(args.model, args.port, args.max_length, args.sigmoid)
    elif args.command == "ocr":
        serve_ocr(
            args.model,
            args.port,
            default_max_tokens=args.max_tokens,
            default_no_repeat_ngram_size=args.no_repeat_ngram_size,
            default_no_repeat_ngram_window=args.no_repeat_ngram_window,
            repetition_penalty=args.repetition_penalty,
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
