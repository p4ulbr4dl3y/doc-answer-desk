"""Bridge OCR API exposing ocrrag Document IR and raw Unlimited-OCR endpoint."""

# FastAPI declares uploads as `File(...)` defaults; that is the framework's idiom, not a bug.
# ruff: noqa: B008

from __future__ import annotations

import contextlib
import mimetypes

import httpx
from fastapi import FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import RedirectResponse
from ocrrag_core import RawDoc
from ocrrag_core.ports import PluginDeps
from ocrrag_plugin_ocr_paddle.engine import PaddleOcr
from ocrrag_plugin_ocr_paddle.settings import PaddleSettings
from ocrrag_plugin_ocr_unlimited.engine import UnlimitedOcr
from ocrrag_plugin_ocr_unlimited.settings import UnlimitedSettings

UNLIMITED_UPSTREAM = "http://127.0.0.1:8099"

paddle_engine: PaddleOcr | None = None
unlimited_engine: UnlimitedOcr | None = None
http_client: httpx.AsyncClient | None = None


@contextlib.asynccontextmanager
async def lifespan(app: FastAPI):
    global paddle_engine, unlimited_engine, http_client

    print("[bridge] Loading PaddleOCR engine...")
    paddle = PaddleOcr()
    await paddle.setup(PaddleSettings(size="tiny", layout=True, tables=False), PluginDeps())
    paddle_engine = paddle
    print("[bridge] PaddleOCR engine ready.")

    print("[bridge] Initializing UnlimitedOcr engine...")
    unlimited = UnlimitedOcr()
    await unlimited.setup(UnlimitedSettings(base_url=UNLIMITED_UPSTREAM), PluginDeps())
    unlimited_engine = unlimited
    print("[bridge] UnlimitedOcr engine ready.")

    http_client = httpx.AsyncClient(timeout=600.0)

    yield

    if http_client:
        await http_client.aclose()


app = FastAPI(
    title="ocrrag OCR Bridge API",
    description=(
        "Unified OCR API compatible with ocrrag IR schemas and Unlimited-OCR wire format."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", include_in_schema=False)
def root():
    return RedirectResponse(url="/docs")


@app.get("/health")
async def health():
    return {
        "status": "ok",
        "paddle": paddle_engine is not None,
        "unlimited": unlimited_engine is not None,
        "unlimited_upstream": UNLIMITED_UPSTREAM,
    }


def _infer_media_type(filename: str, header_bytes: bytes) -> str:
    guessed, _ = mimetypes.guess_type(filename)
    if guessed:
        return guessed
    if header_bytes.startswith(b"%PDF"):
        return "application/pdf"
    if header_bytes.startswith(b"\x89PNG"):
        return "image/png"
    if header_bytes.startswith(b"\xff\xd8"):
        return "image/jpeg"
    return "application/octet-stream"


@app.post("/ocr/paddle", summary="Run PaddleOCR -> ocrrag Document IR")
async def ocr_paddle(file: UploadFile = File(...)):
    """Run PP-OCRv6 + PP-DocLayoutV3 and return full ocrrag Document JSON."""
    if paddle_engine is None:
        raise HTTPException(status_code=503, detail="PaddleOCR not ready")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    filename = file.filename or "upload.png"
    media_type = file.content_type or _infer_media_type(filename, data[:16])

    raw = RawDoc(uri=filename, data=data, media_type=media_type)
    doc = await paddle_engine.to_document(raw)
    return doc.model_dump()


@app.post("/ocr/unlimited", summary="Run Unlimited-OCR -> ocrrag Document IR")
async def ocr_unlimited(file: UploadFile = File(...)):
    """Run Unlimited-OCR-2 through ocrrag parser and return full ocrrag Document JSON."""
    if unlimited_engine is None:
        raise HTTPException(status_code=503, detail="Unlimited-OCR not ready")

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file")

    filename = file.filename or "upload.png"
    media_type = file.content_type or _infer_media_type(filename, data[:16])

    raw = RawDoc(uri=filename, data=data, media_type=media_type)
    doc = await unlimited_engine.to_document(raw)
    return doc.model_dump()


@app.post("/v1/chat/completions", summary="Raw Unlimited-OCR OpenAI wire endpoint")
@app.post("/chat/completions", include_in_schema=False)
async def proxy_chat_completions(request: Request):
    """Proxy directly to the Unlimited-OCR MLX/llama-server backend."""
    if not http_client:
        raise HTTPException(status_code=503, detail="HTTP client not ready")

    body = await request.body()
    headers = dict(request.headers)
    headers.pop("host", None)
    headers.pop("content-length", None)

    try:
        upstream_resp = await http_client.post(
            f"{UNLIMITED_UPSTREAM}/v1/chat/completions",
            content=body,
            headers=headers,
        )
        return Response(
            content=upstream_resp.content,
            status_code=upstream_resp.status_code,
            headers=dict(upstream_resp.headers),
            media_type=upstream_resp.headers.get("content-type", "application/json"),
        )
    except httpx.RequestError as exc:
        raise HTTPException(
            status_code=502,
            detail=f"Cannot reach Unlimited-OCR upstream at {UNLIMITED_UPSTREAM}: {exc}",
        ) from exc


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8095)
