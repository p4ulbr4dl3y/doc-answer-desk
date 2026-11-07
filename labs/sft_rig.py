"""The local Metal rig an SFT run stands on: spec, registry, corpus chunks.

Nothing here is production code. It wires the same plugins the HTTP API serves (Giga
embeddings on :8098, ru-reranker-edge-150m on :8090, `plain` over opencode-go) into one
process so a dataset can be built without a server in the middle. The replay OCR plugin
ships with `ocrrag_eval`, not with the plugins, so it is registered here instead of
being discovered as an entry point.

Every knob that differs between machines is an environment variable, because the values
below name one particular rig:

    OCRRAG_DSN         postgres DSN                  (postgresql://yegor@127.0.0.1:5432/ocrrag)
    OCRRAG_NS_SUFFIX   last 8 chars of the namespace (539ccb02)
    OCRRAG_NS_TABLE    chunk table                   (metal_chunks)
    OCRRAG_AUTH        auth.json with the provider key (~/.pi/agent/auth.json)
    SFT_STATE          where the rendered spec lives  (~/.cache/ocrrag/sft)
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

import psycopg
import yaml
from ocrrag_core import Registry
from ocrrag_eval.replay import REPLAY_MEDIA_TYPE, ReplayOcr
from ocrrag_plugin_answerer_plain.settings import default_system_prompt

HERE = Path(__file__).resolve().parent
TEMPLATE = HERE / "sft_spec.tmpl.yaml"
OPENCODE_URL = "https://opencode.ai/inference/go/openai/v1"
DEFAULT_MODEL = "deepseek-v4.1-flash"
CORPUS = os.environ.get("OCRRAG_CORPUS", "doc2seek-distill")
CORPUS_VERSION = os.environ.get("OCRRAG_CORPUS_VERSION", "uocr2-q4km-ru-20261028")
USER_AGENT = os.environ.get("ANSWERER_USER_AGENT", "opencode/1.0")
REASONING_EFFORT = os.environ.get("ANSWERER_REASONING_EFFORT", "none")
MAX_TOKENS = os.environ.get("ANSWERER_MAX_TOKENS", "1200")
# The reranker can live behind a tunnel; the key is empty for the local server.
RERANK_BASE_URL = os.environ.get("RERANK_BASE_URL", "http://127.0.0.1:8090")
RERANK_KEY = os.environ.get("RERANK_API_KEY", "")
RERANK_TIMEOUT_S = os.environ.get("RERANK_TIMEOUT_S", "120")

DSN = os.environ.get("OCRRAG_DSN", "postgresql://yegor@127.0.0.1:5432/ocrrag")
NS_SUFFIX = os.environ.get("OCRRAG_NS_SUFFIX", "539ccb02")
TABLE = os.environ.get("OCRRAG_NS_TABLE", "metal_chunks")
AUTH = Path(os.environ.get("OCRRAG_AUTH", "~/.pi/agent/auth.json")).expanduser()
STATE = Path(os.environ.get("SFT_STATE", "~/.cache/ocrrag/sft")).expanduser()

# Reused across runs so a rerun keeps the same session bucket on the provider.
SESSION_FILE = STATE / "opencode-session.txt"


def _session() -> str:
    STATE.mkdir(parents=True, exist_ok=True)
    if SESSION_FILE.exists():
        return SESSION_FILE.read_text().strip()
    value = str(uuid.uuid4())
    SESSION_FILE.write_text(value)
    return value


def render_spec(prompt_file: Path | None = None) -> Path:
    """Materialise the spec with the key inside; the file is private and never committed."""
    STATE.mkdir(parents=True, exist_ok=True)
    text = TEMPLATE.read_text()
    key = json.loads(AUTH.read_text())["opencode-go"]["key"]
    # The teacher is swapped by environment, never by editing the generated spec: the same rig has
    # to be able to point at a second provider without the template and the file disagreeing.
    text = (
        text.replace("__OPENCODE_KEY__", key)
        .replace("__CORPUS__", CORPUS)
        .replace("__CORPUS_VERSION__", CORPUS_VERSION)
        .replace("__ANSWERER_BASE_URL__", os.environ.get("ANSWERER_BASE_URL", OPENCODE_URL))
        .replace("__ANSWERER_MODEL__", os.environ.get("ANSWERER_MODEL", DEFAULT_MODEL))
        .replace("__ANSWERER_KEY__", os.environ.get("ANSWERER_API_KEY", key))
        .replace("__OPENCODE_SESSION__", os.environ.get("ANSWERER_SESSION") or _session())
        .replace("__ANSWERER_USER_AGENT__", USER_AGENT)
        .replace("__ANSWERER_MAX_TOKENS__", MAX_TOKENS)
        .replace(
            "        # __REASONING_EFFORT_PLAIN__",
            f"        reasoning_effort: {REASONING_EFFORT}" if REASONING_EFFORT else "",
        )
        .replace(
            "      # __REASONING_EFFORT_AGENT__",
            f"      extra_body:\n        reasoning_effort: {REASONING_EFFORT}"
            if REASONING_EFFORT
            else "      extra_body: {}",
        )
        .replace("__RERANK_BASE_URL__", RERANK_BASE_URL)
        .replace("__RERANK_KEY__", RERANK_KEY)
        .replace("__RERANK_TIMEOUT_S__", RERANK_TIMEOUT_S)
        .replace("__DSN__", DSN)
        .replace("__NS_TABLE__", TABLE)
    )
    # The prompt is not optional. It used to be: without `prompt_file` the placeholder line stayed a
    # comment, the spec simply had no `system_prompt`, and the builder sent "" to the provider - so
    # 1356 answers were paid for without the rules production sends. Leaving a placeholder in the
    # generated spec is now an error, never a default.
    if prompt_file is None:
        # Ask the template which verdict mode it serves, so the default prompt matches the mode.
        stages = yaml.safe_load(text).get("stages") or []
        plain = next(
            st for st in stages if st.get("port") == "answerer" and st.get("plugin") == "plain"
        )
        json_verdict = bool((plain.get("config") or {}).get("json_verdict"))
    prompt = (
        prompt_file.read_text() if prompt_file is not None else default_system_prompt(json_verdict)
    )
    if not prompt.strip():
        raise ValueError(f"system prompt is empty: {prompt_file or 'plugin default'}")
    # A YAML block scalar brings its own trailing newline, so `|` turned a 2272-byte prompt into
    # 2273. `served_system_prompt` then joined "Формат ответа" after that extra newline, and the
    # spec produced a prompt one blank line away from the one the dataset pinned: same rules, a
    # different hash, and a target that no longer matches what production sends. Chomping is the
    # difference between a prompt and a prompt-shaped string.
    body = "\n".join("        " + line for line in prompt.rstrip("\n").splitlines())
    text = text.replace("      # __SYSTEM_PROMPT_BLOCK__", "      system_prompt: |-\n" + body)
    leftover = re.findall(r"__[A-Z_]+__", text)
    if leftover:
        raise ValueError(f"spec placeholders left unfilled: {sorted(set(leftover))}")
    # The prompt must survive the round trip byte for byte: the dataset pins its sha, and a spec
    # that seeds a one-byte-different prompt makes every row it builds unmatchable against serving.
    stages = yaml.safe_load(text).get("stages") or []
    loaded = next(
        (st.get("config") or {}).get("system_prompt")
        for st in stages
        if st.get("port") == "answerer" and st.get("plugin") == "plain"
    )
    if loaded != prompt.rstrip("\n"):
        raise ValueError(
            f"system prompt changed on the way into the spec: {len(loaded or '')} bytes, "
            f"expected {len(prompt.rstrip(chr(10)))}"
        )
    path = STATE / "spec.generated.yaml"
    path.write_text(text)
    path.chmod(0o600)
    return path


def registry() -> Registry:
    registry = Registry()
    registry.load()
    registry.register("ocr", "replay", ReplayOcr)
    return registry


def document_titles(ns: str) -> dict[str, str]:
    with psycopg.connect(DSN) as connection, connection.cursor() as cursor:
        cursor.execute(f"select document_id, title from {TABLE}_documents where ns = %s", (ns,))
        return dict(cursor.fetchall())


def topic_overlap(first: str, second: str) -> int:
    """Cheap same-topic signal: a hard negative must come from a comparable document."""
    words = lambda t: set(re.findall(r"[а-яёa-z]{4,}", t.casefold()))  # noqa: E731
    return len(words(first) & words(second))


def pick_chunks(
    plain: int,
    table: int,
    per_document: int = 1,
    chars: tuple[int, int] = (400, 3200),
    split: str = "",
    exclude: set[str] | None = None,
    shard: tuple[int, int] | None = None,
) -> list[dict[str, Any]]:
    """Stratified by document, round-robin: every document contributes before any repeats.

    Splits are made by `document_id`, so several chunks of one document are legal and stay
    in one split. Round-robin matters anyway: a run of 750 chunks must not be 7 documents.

    `chars` bounds the fragment: the chunker emits up to ~3200, and a narrow window
    (400-1400) leaves only 42 plain chunks in the whole corpus - not enough for a run.

    `exclude` is the set of chunks an earlier run already paid for: the corpus holds 2397
    fragments and 940 of them are in `plain-v1`, so a top-up that ignores this asks the same
    questions again and pays twice for the same row.

    `exclude` is not enough to keep two builders apart. Both walk the same ordered pool, so a
    second process skips what the first has already *finished* and then asks the same chunks
    the first is working on right now - paying twice for the same row and racing on the same
    `chunk_id`. `shard=(i, n)` partitions the pool by chunk id up front, so the two runs cannot
    overlap at all and either one can be resumed without knowing anything about the other.

    `split` filters by the document bucket *after* the query: 80/10/10 by document hash leaves
    ~10% of the corpus in test, and a table slice added for its own sake must reach the test
    split or nothing can be measured on it. Splitting inside SQL would mean a second copy of
    the bucket rule, so the filter lives where `split_of` lives.
    """
    out: list[dict[str, Any]] = []
    with psycopg.connect(DSN) as connection, connection.cursor() as cursor:
        for kind, limit, where in (
            (
                "plain",
                plain,
                "position('<table>' in text) = 0 and length(text)"
                f" between {chars[0]} and {chars[1]}",
            ),
            (
                "table",
                table,
                "position('<table>' in text) > 0 and length(text)"
                f" between {min(200, chars[0])} and {chars[1]}",
            ),
        ):
            if limit <= 0:
                continue
            # Paid work is dropped *before* the per-document window, not after it. Ranking first
            # meant `per_document` counted the chunks we had already bought: on 2026-11-04 a top-up
            # asked for 300 plain and got 27, because the first 40 chunks of 92 documents were paid
            # and every other chunk of those documents was unreachable. A pool cap is not a budget.
            cursor.execute(
                f"""select chunk_id, document_id, text, page_from, page_to, ns from (
                        select chunk_id, document_id, text, page_from, page_to, ns,
                               row_number() over (
                                   partition by document_id order by md5(chunk_id)
                               ) as rn
                        from {TABLE}
                        where {where} and right(ns, 8) = %s
                          and not (chunk_id = any(%s))
                    ) q where rn <= %s order by rn, md5(document_id)""",
                (NS_SUFFIX, sorted(exclude) if exclude else [], per_document),
            )
            taken = 0
            for chunk_id, document_id, text, page_from, page_to, ns in cursor.fetchall():
                if split and _split_of(document_id) != split:
                    continue
                if shard and _shard_of(chunk_id) % shard[1] != shard[0]:
                    continue
                if taken >= limit:
                    break
                taken += 1
                out.append(
                    {
                        "kind": kind,
                        "chunk_id": chunk_id,
                        "document_id": document_id,
                        "text": text,
                        "page_from": page_from,
                        "page_to": page_to,
                        "ns": ns,
                    }
                )
    return out


def _shard_of(chunk_id: str) -> int:
    """Stable across processes and machines: the shard must not depend on run order."""
    return int(hashlib.sha256(chunk_id.encode()).hexdigest()[:8], 16)


def _split_of(document_id: str) -> str:
    bucket = int(hashlib.sha256(document_id.encode()).hexdigest()[:8], 16) % 100
    return "train" if bucket < 80 else "val" if bucket < 90 else "test"


def chunk_row(chunk_id: str | None, kind: str) -> dict[str, Any]:
    """One chunk by id, or one pseudo-random chunk of the asked kind."""
    where = {
        "plain": "position('<table>' in text) = 0 and length(text) between 400 and 1400",
        "table": "position('<table>' in text) > 0",
    }[kind]
    sql = f"select ns, chunk_id, document_id, text, page_from, page_to from {TABLE} "
    if chunk_id:
        sql += "where chunk_id = %s limit 1"
        params: tuple[Any, ...] = (chunk_id,)
    else:
        sql += "where right(ns, 8) = %s and " + where + " order by md5(chunk_id) limit 1"
        params = (NS_SUFFIX,)
    with psycopg.connect(DSN) as connection, connection.cursor() as cursor:
        cursor.execute(sql, params)
        ns, cid, doc, text, page_from, page_to = cursor.fetchone()
    return {
        "ns": ns,
        "chunk_id": cid,
        "document_id": doc,
        "kind": kind,
        "text": text,
        "page_from": page_from,
        "page_to": page_to,
    }


__all__ = [
    "REPLAY_MEDIA_TYPE",
    "chunk_row",
    "document_titles",
    "pick_chunks",
    "registry",
    "render_spec",
    "topic_overlap",
]
