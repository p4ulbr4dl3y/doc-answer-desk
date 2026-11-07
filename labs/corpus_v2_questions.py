"""Ask one `beam-free` question per corpus-v2 chunk, append-only and resumable.

Runs where the gateway is reachable (the Colab VM, not the Mac: the model answers
`403 RegionError` from this country). Reads `chunks-v2/<doc>.jsonl` from the HF dataset,
writes `questions-v2/<doc>.jsonl`, and uploads the file every few rows so a dead session
loses at most the rows in flight.

The output is a question store, not an SFT row: `messages` and `target` are still missing
because they require the real retrieval window and the real answerer.

    python corpus_v2_questions.py --docs finance__cbr-ru__ofs-4q2025-1q2026-d2c6709e
"""

from __future__ import annotations

import argparse
import concurrent.futures
import datetime
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

REPO = "p4ulbr4dl3y/ocrrag-plain-corpus-v2"
API = "https://opencode.ai/inference/go/openai/v1/chat/completions"
MODEL = "beam-free"
SESSION = "ses_ocrrag_v2_qa"
BAD_QUESTION = re.compile(
    r"colspan|rowspan|<t[rd]>|ячеек объедин|объедин\w* по горизонтали|объедин\w* по вертикали"
    r"|в сноск|на какой странице|оглавлен|в этом фрагменте|в тексте выше"
    r"|в таблиц|в строке|во второй строк|в последн\w* строк|в столбц|в графе"
    r"|в предпоследн\w* строк"
    r"|номер (рисунк|табл|раздел|схем)|рис\.|табл\.|рисунке|рисунка|схем[аы]",
    re.IGNORECASE,
)
TEXT_LIMITS = {"plain": (400, 3200), "table": (200, 3200)}
RETRIES = 4


def norm(text: str) -> str:
    return re.sub(
        r"\s+", " ", re.sub(r"[«»\"'`*_]", "", text.casefold().replace("\u00a0", " "))
    ).strip()


def digits(text: str) -> str:
    return re.sub(r"[^0-9a-zа-яё]+", "", text)


def contains(haystack: str, needle: str) -> bool:
    needle_norm, haystack_norm = norm(needle), norm(haystack)
    return bool(needle_norm) and (
        needle_norm in haystack_norm or digits(needle_norm) in digits(haystack_norm)
    )


NUMBERS = re.compile(r"\d[\d \u00a0]*(?:[.,]\d+)?")
DATE = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b")
BOILERPLATE = {
    "строка",
    "строке",
    "строки",
    "столбец",
    "столбце",
    "столбца",
    "таблица",
    "таблице",
    "графа",
    "графе",
    "значение",
    "период",
    "периоде",
    "данные",
    "ячейка",
    "ячейке",
    "январь",
    "январе",
    "февраль",
    "феврале",
    "март",
    "марте",
    "апрель",
    "апреле",
    "июнь",
    "июне",
    "июль",
    "июле",
    "август",
    "августе",
    "сентябрь",
    "сентябре",
    "октябрь",
    "октябре",
    "ноябрь",
    "ноябре",
    "декабрь",
    "декабре",
    "годовых",
    "месяц",
    "месяце",
}


def _tighten(text: str) -> str:
    return re.sub(r"(?<=\d)[ \u00a0](?=\d)", "", text or "")


def _numbers_agree(haystack: str, needle: str) -> bool:
    hay = _tighten(haystack)
    tightened = _tighten(needle)
    for date in DATE.findall(tightened):
        if date not in hay:
            return False
    for index, raw in enumerate(NUMBERS.findall(DATE.sub(" ", tightened))):
        number = re.sub(r"[^\d.,]", "", raw).strip(".,")
        digits_here = re.sub(r"\D", "", number)
        if not digits_here or (index > 0 and len(digits_here) < 3):
            continue
        if not re.search(rf"(?<![\d.,]){re.escape(number)}(?![\d])", hay):
            return False
    return True


def _label_words(reference: str) -> list[str]:
    words = []
    for token in norm(reference).split():
        word = re.sub(r"[^a-zа-яё]", "", token)
        if len(word) > 3 and not word.isdigit() and word not in BOILERPLATE:
            words.append(word)
    return words


def _words_agree(haystack: str, needle: str, share: float = 0.5) -> bool:
    words = _label_words(needle)
    if not words:
        return True
    hay_words = [re.sub(r"[^a-zа-яё]", "", token) for token in norm(haystack).split()]
    hay_words = [word for word in hay_words if word]

    def matched(word: str) -> bool:
        stem = word[:4]
        return any(other.startswith(stem) or stem.startswith(other[:4]) for other in hay_words)

    return sum(1 for word in words if matched(word)) / len(words) >= share


def fact_in(haystack: str, needle: str) -> bool:
    # Cell references are read from `<td>` markup; tags must not join the label words.
    haystack = re.sub(r"<[^>]+>", " ", haystack)
    if not (needle or "").strip():
        return False
    if norm(needle) in norm(haystack):
        return True
    if not _numbers_agree(haystack, needle):
        return False
    return _words_agree(haystack, needle, share=0.5 if NUMBERS.search(needle) else 0.8)


def extract_json(text: str) -> dict[str, Any]:
    body = (text or "").strip()
    if body.startswith("```"):
        body = re.sub(r"^```[a-z]*\s*|\s*```$", "", body)
    match = re.search(r"\{.*\}", body, re.S)
    if not match:
        raise ValueError(f"no json in {text[:120]!r}")
    return json.loads(match.group(0))


def timestamp() -> str:
    return datetime.datetime.now(datetime.UTC).isoformat(timespec="seconds")


def bearer(path: pathlib.Path) -> str:
    return path.read_text().strip()


def hf_url(path: str) -> str:
    return f"https://huggingface.co/datasets/{REPO}/resolve/main/{path}"


def download(path: str, dest: pathlib.Path, token: str) -> bool:
    if dest.exists() and dest.stat().st_size:
        return True
    dest.parent.mkdir(parents=True, exist_ok=True)
    request = urllib.request.Request(hf_url(path), headers={"Authorization": f"Bearer {token}"})
    try:
        with urllib.request.urlopen(request, timeout=90) as response:
            dest.write_bytes(response.read())
        return True
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return False
        raise


def rows(path: pathlib.Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def write_rows(path: pathlib.Path, values: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="utf-8") as sink:
        for value in values:
            sink.write(json.dumps(value, ensure_ascii=False) + "\n")
    tmp.replace(path)


def upload(path: pathlib.Path, token: str) -> None:
    env = dict(os.environ, HF_TOKEN=token)
    result = subprocess.run(
        [
            "hf",
            "upload",
            REPO,
            str(path),
            f"questions-v2/{path.name}",
            "--repo-type",
            "dataset",
            "--commit-message",
            f"questions-v2: {path.stem}",
        ],
        capture_output=True,
        text=True,
        env=env,
        timeout=180,
    )
    if result.returncode:
        raise RuntimeError(f"hf upload failed: {result.stderr[-500:]}")


INDEX_RE = re.compile(r"ПЕРЕЧЕНЬ\s+(?:РИСУНКОВ|ТАБЛИЦ)|СПИСОК\s+(?:РИСУНКОВ|ТАБЛИЦ)", re.I)
REF_RE = re.compile(r"(?:Рис\.|Табл\.)\s*\d+")


def is_index(chunk: dict[str, Any]) -> bool:
    """A list of figures/tables is a table by markup and a table of contents by meaning."""
    text = chunk.get("text") or ""
    if INDEX_RE.search(text):
        return True
    return len(REF_RE.findall(text)) >= 8


def pick(chunks: list[dict[str, Any]], per_doc: int) -> list[dict[str, Any]]:
    """All tables first, then plain, so the table slice is not lost to a document cap."""
    tables = [
        chunk
        for chunk in chunks
        if chunk["kind"] == "table"
        and not is_index(chunk)
        and TEXT_LIMITS["table"][0] <= chunk["chars"] <= TEXT_LIMITS["table"][1]
    ]
    plains = [
        chunk
        for chunk in chunks
        if chunk["kind"] == "plain"
        and TEXT_LIMITS["plain"][0] <= chunk["chars"] <= TEXT_LIMITS["plain"][1]
    ]
    tables.sort(key=lambda chunk: (-sum(char.isdigit() for char in chunk["text"]), chunk["order"]))
    return tables[:per_doc] + plains[: max(0, per_doc - len(tables))]


def call(
    prompt: str,
    text: str,
    key: str,
    timeout_s: float,
    proxy: str = "",
    boost: int = 0,
) -> tuple[str, dict[str, Any], int, str]:
    """Three attempts with different requests; beam-free sometimes spends the budget thinking."""
    last = ""
    for attempt, (temperature, max_tokens) in enumerate(((0.0, 1100), (0.4, 1400), (0.8, 1800)), 1):
        max_tokens += boost
        body = {
            "model": MODEL,
            "messages": [{"role": "user", "content": f"{prompt}\n\nФрагмент:\n{text}"}],
            "max_tokens": max_tokens,
            "temperature": temperature,
            "reasoning_effort": "low",
        }
        payload = json.dumps(body)
        if proxy:
            # The gateway answers `403 RegionError` from this country. The project already has
            # an SSH SOCKS tunnel for exactly this (`exa-tunnel` -> f1, port 10808).
            result = subprocess.run(
                [
                    "curl",
                    "-sS",
                    "--fail-with-body",
                    "--max-time",
                    str(int(timeout_s)),
                    "--socks5-hostname",
                    proxy,
                    "-H",
                    f"Authorization: Bearer {key}",
                    "-H",
                    "Content-Type: application/json",
                    "-H",
                    "User-Agent: opencode/2.1.4",
                    "-H",
                    f"x-opencode-session: {SESSION}",
                    "--data-binary",
                    "@-",
                    API,
                ],
                input=payload,
                capture_output=True,
                text=True,
            )
            if result.returncode:
                if attempt < 3:
                    time.sleep(2**attempt)
                    continue
                raise RuntimeError(f"curl {result.returncode}: {result.stderr[-300:]!r}")
            try:
                reply = json.loads(result.stdout)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"bad json from gateway: {result.stdout[:200]!r}") from exc
        else:
            request = urllib.request.Request(
                API,
                data=payload.encode(),
                headers={
                    "Authorization": f"Bearer {key}",
                    "Content-Type": "application/json",
                    "User-Agent": "opencode/2.1.4",
                    "x-opencode-session": SESSION,
                },
            )
            try:
                with urllib.request.urlopen(request, timeout=timeout_s) as response:
                    reply = json.loads(response.read())
            except urllib.error.HTTPError as exc:
                if exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                    time.sleep(2**attempt)
                    continue
                raise RuntimeError(f"http {exc.code}: {exc.read()[:300]!r}") from exc
        choice = (reply.get("choices") or [{}])[0]
        content = (choice.get("message") or {}).get("content") or ""
        finish = str(choice.get("finish_reason") or "")
        last = content
        if not content.strip():
            continue
        if finish == "length":
            continue
        return content, reply.get("usage") or {}, attempt, finish
    raise RuntimeError(f"empty content after 3 attempts: {last[:120]!r}")


RETRY_SUFFIX = (
    "\n\nНапоминание: запрещено спрашивать про страницы, рисунки, таблицы, разделы, "
    "номера и вёрстку. Нужен факт из ячейки или текста, а не геометрия документа."
)


def make_record(
    chunk: dict[str, Any],
    prompts: dict[str, Any],
    key: str,
    timeout_s: float,
    proxy: str = "",
) -> dict[str, Any]:
    prompt = prompts[chunk["kind"]]
    started = time.time()
    question = reference = ""
    usage: dict[str, Any] = {}
    attempts = 0
    finish = ""
    error = ""
    retried = 0
    for round_no in range(2):
        try:
            content, got, made_attempts, got_finish = call(
                prompt + (RETRY_SUFFIX if round_no else ""),
                chunk["text"],
                key,
                timeout_s,
                proxy,
                boost=round_no * 400,
            )
        except Exception as exc:  # one bad chunk must not lose the run
            error = f"{type(exc).__name__}: {exc}"[:500]
            break
        attempts += made_attempts
        finish = got_finish
        for key_name in ("prompt_tokens", "completion_tokens"):
            usage[key_name] = int(usage.get(key_name) or 0) + int(got.get(key_name) or 0)
        reasoning = (got.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0
        usage["reasoning_tokens"] = int(usage.get("reasoning_tokens") or 0) + int(reasoning)
        usage["cost"] = float(usage.get("cost") or 0) + float(got.get("cost") or 0)
        usage["list_cost"] = float(usage.get("list_cost") or 0) + float(
            (got.get("opencode") or {}).get("list_cost") or 0
        )
        try:
            made = extract_json(content)
        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"[:500]
            if round_no == 0:
                retried = 1
                continue
            break
        question = str(made.get("question") or "").strip()
        reference = str(made.get("answer") or "").strip()
        if question and reference and not BAD_QUESTION.search(question):
            error = ""
            break
        retried = round_no + 1
    elapsed = round(time.time() - started, 3)
    return {
        "chunk_id": chunk["chunk_id"],
        "document_id": chunk["document_id"],
        "doc_id": chunk["doc_id"],
        "corpus_version": chunk["corpus_version"],
        "ocr_run": chunk["ocr_run"],
        "category": chunk["category"],
        "kind": chunk["kind"],
        "order": chunk["order"],
        "page_from": chunk["page_from"],
        "page_to": chunk["page_to"],
        "chars": chunk["chars"],
        "text_sha256": chunk["text_sha256"],
        "question": question,
        "reference": reference,
        "question_teacher": MODEL,
        "prompt_version": f"{chunk['kind']}-q-v1",
        "prompt_sha256": prompts["sha256"][chunk["kind"]],
        "attempts": attempts,
        "retried": retried,
        "elapsed_s": elapsed,
        "finish_reason": finish,
        "usage": {
            "prompt": usage.get("prompt_tokens"),
            "completion": usage.get("completion_tokens"),
            "reasoning": usage.get("reasoning_tokens"),
            "cost_usd": usage.get("cost"),
            "list_cost_usd": usage.get("list_cost"),
        },
        "accepted": bool(
            question and reference and not BAD_QUESTION.search(question) and not error
        ),
        "checks": {
            "question_guard": not bool(BAD_QUESTION.search(question)),
            "ref_in_chunk": fact_in(chunk["text"], reference),
        },
        "error": error,
        "created_at": timestamp(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="corpus_v2_questions", description=__doc__.splitlines()[0]
    )
    parser.add_argument("--docs", nargs="*", default=[])
    parser.add_argument(
        "--chunks-dir", type=pathlib.Path, default=pathlib.Path("/content/chunks-v2")
    )
    parser.add_argument(
        "--out-dir", type=pathlib.Path, default=pathlib.Path("/content/questions-v2")
    )
    parser.add_argument("--key-file", type=pathlib.Path, default=pathlib.Path("/content/.oc_key"))
    parser.add_argument(
        "--token-file", type=pathlib.Path, default=pathlib.Path("/content/.hf_token")
    )
    parser.add_argument(
        "--prompts-file", type=pathlib.Path, default=pathlib.Path("/content/prompts-v1.json")
    )
    parser.add_argument("--per-doc", type=int, default=30)
    parser.add_argument("--concurrency", type=int, default=4)
    parser.add_argument("--timeout", type=float, default=180.0)
    parser.add_argument(
        "--proxy",
        default="",
        help="SOCKS5 host:port for the blocked gateway, e.g. 127.0.0.1:10808 (exa-tunnel)",
    )
    parser.add_argument("--retry-rejected", action="store_true")
    parser.add_argument("--upload-every", type=int, default=10)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--no-upload", action="store_true")
    args = parser.parse_args(argv)

    token = bearer(args.token_file) if args.token_file.exists() else os.environ.get("HF_TOKEN", "")
    if not token:
        parser.error("no HF token: pass --token-file or export HF_TOKEN")
    key = bearer(args.key_file)
    prompts = json.loads(args.prompts_file.read_text())
    if not args.docs:
        manifest = args.chunks_dir / "manifest.jsonl"
        if not manifest.exists():
            download("chunks-v2/manifest.jsonl", manifest, token)
        args.docs = sorted(row["doc_id"] for row in rows(manifest))
    args.out_dir.mkdir(parents=True, exist_ok=True)

    total_new = 0
    for doc_id in args.docs:
        source = args.chunks_dir / f"{doc_id}.jsonl"
        if not download(f"chunks-v2/{doc_id}.jsonl", source, token):
            print(f"skip {doc_id}: no chunks", file=sys.stderr)
            continue
        out = args.out_dir / f"{doc_id}.jsonl"
        remote = args.out_dir / f".remote-{doc_id}.jsonl"
        chunks = rows(source)
        index_ids = {chunk["chunk_id"] for chunk in chunks if is_index(chunk)}
        if download(f"questions-v2/{doc_id}.jsonl", remote, token):
            existing = {row["chunk_id"]: row for row in rows(remote)}
            if args.retry_rejected:
                existing = {
                    k: v
                    for k, v in existing.items()
                    if v.get("accepted")
                    and not BAD_QUESTION.search(v.get("question") or "")
                    and k not in index_ids
                }
            local = {row["chunk_id"]: row for row in rows(out)}
            if args.retry_rejected:
                local = {
                    k: v
                    for k, v in local.items()
                    if v.get("accepted")
                    and not BAD_QUESTION.search(v.get("question") or "")
                    and k not in index_ids
                }
            existing.update(local)
            write_rows(out, [existing[key] for key in sorted(existing)])
            remote.unlink(missing_ok=True)
        done = {row["chunk_id"] for row in rows(out)}
        wanted = [chunk for chunk in pick(chunks, args.per_doc) if chunk["chunk_id"] not in done]
        if args.limit:
            wanted = wanted[: args.limit]
        print(f"{doc_id}: {len(done)} done, {len(wanted)} queued", flush=True)
        if not wanted:
            continue

        lock = threading.Lock()
        new = 0
        with (
            out.open("a", encoding="utf-8") as sink,
            concurrent.futures.ThreadPoolExecutor(max_workers=args.concurrency) as pool,
        ):
            futures = {
                pool.submit(make_record, chunk, prompts, key, args.timeout, args.proxy): chunk
                for chunk in wanted
            }
            for future in concurrent.futures.as_completed(futures):
                record = future.result()
                with lock:
                    sink.write(json.dumps(record, ensure_ascii=False) + "\n")
                    sink.flush()
                    os.fsync(sink.fileno())
                    new += 1
                    total_new += 1
                    mark = "ok" if record["accepted"] else "bad"
                    print(
                        f"  {new:3d}/{len(wanted)} {record['chunk_id'][:12]} "
                        f"{record['kind']:5} {mark} {record['elapsed_s']:6.1f}s",
                        flush=True,
                    )
                    if not args.no_upload and new % args.upload_every == 0:
                        upload(out, token)
        if not args.no_upload:
            upload(out, token)
        print(f"{doc_id}: wrote {new} new rows", flush=True)
    print(f"total new {total_new}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
