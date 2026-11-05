"""Compare a store that lives in a file with the store that serves.

The reward must come from the same environment the deployment runs. When the store moves off
postgres - onto a Colab box with the corpus in a tensor - the risk is silent: a differently
normalised vector, a missing namespace filter, a different `k`, and every number moves while
nothing looks broken. So the file is not trusted until it has answered the same questions as the
server and the answers line up.

What is compared is the retrieval stage, because that is what the store decides: the ids the
server returns must appear in the same order among the file's top candidates, and the top-6 by
cosine should be the same chunks. The rerank that follows is a separate model and a separate gate.

    python labs/deep_corpus_parity.py --npz corpus.npz --url http://127.0.0.1:9101 \
        --token-file env.token --emb-url http://127.0.0.1:8098 --rows val.jsonl --limit 30
"""

from __future__ import annotations

import argparse
import json
import pathlib
import sys
import urllib.request

import numpy as np

INSTRUCTION = "Instruct: Найди фрагмент документа, отвечающий на вопрос пользователя\nQuery: "
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))


def post(url: str, body: dict, token: str = "") -> dict:
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(
        url, data=json.dumps(body, ensure_ascii=False).encode(), headers=headers
    )
    with urllib.request.urlopen(request, timeout=600) as response:
        return json.loads(response.read())


def embed(url: str, text: str) -> np.ndarray:
    body = post(url.rstrip("/") + "/v1/embeddings", {"input": [text], "model": "emb"})
    vector = np.asarray(body["data"][0]["embedding"], dtype=np.float32)
    return vector / (np.linalg.norm(vector) + 1e-12)


def questions(path: pathlib.Path, limit: int) -> list[str]:
    seen: list[str] = []
    for line in path.read_text().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        text = next((m["content"] for m in row["prompt"] if m.get("role") == "user"), "")
        # The user turn carries the question plus the previous attempt in one message; the tool
        # takes a query of at most 512 characters, so the question itself is the first line.
        text = text.strip().split("\n")[0].removeprefix("Вопрос:").strip()[:512]
        if text and text not in seen:
            seen.append(text)
        if len(seen) >= limit:
            break
    return seen


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--npz", required=True)
    parser.add_argument("--url", required=True, help="the env server that serves")
    parser.add_argument("--token-file", default="")
    parser.add_argument("--emb-url", required=True, help="the embedder that serves")
    parser.add_argument("--rows", required=True)
    parser.add_argument("--limit", type=int, default=30)
    parser.add_argument("--namespace", default="", help="default: the served namespace in the file")
    parser.add_argument("--candidates", type=int, default=40)
    parser.add_argument("--top", type=int, default=6)
    args = parser.parse_args()

    from deep_env_client import Env

    data = np.load(pathlib.Path(args.npz).expanduser(), allow_pickle=True)
    matrix, meta = data["matrix"], data["meta"]
    namespace = (
        args.namespace or sorted({row[0] for row in meta if str(row[0]).endswith("2021b1ed")})[0]
    )
    keep = [index for index, row in enumerate(meta) if row[0] == namespace]
    subset = matrix[keep]
    ids = [meta[index][1] for index in keep]
    token = (
        pathlib.Path(args.token_file).expanduser().read_text().strip() if args.token_file else ""
    )
    env = Env(args.url, token)

    rows, exact, within = [], 0, 0
    for question in questions(pathlib.Path(args.rows).expanduser(), args.limit):
        vector = embed(args.emb_url, INSTRUCTION + question)
        order = np.argsort(-(subset @ vector))
        candidates = [ids[index] for index in order[: args.candidates]]
        local_top = candidates[: args.top]
        observation = env.call([question])
        served = list(observation.ids)
        exact += served == local_top
        within += all(chunk in candidates for chunk in served)
        rows.append(
            {
                "question": question[:80],
                "served": served,
                "local_top": local_top,
                "served_ranks": [
                    candidates.index(chunk) if chunk in candidates else None for chunk in served
                ],
            }
        )

    report = {
        "rows": len(rows),
        "namespace": namespace,
        "chunks_in_namespace": len(keep),
        "served_equal_local_top": exact,
        "served_within_candidates": within,
        "details": rows,
    }
    print(
        json.dumps(
            {key: value for key, value in report.items() if key != "details"}, ensure_ascii=False
        )
    )
    for row in rows:
        if row["served"] != row["local_top"]:
            print(json.dumps(row, ensure_ascii=False)[:400])
    if report["rows"] and within < report["rows"]:
        print(
            "стоп: сервер отдаёт чанки, которых нет в файле - фильтр или нормализация разошлись",
            file=sys.stderr,
        )
    return 0 if within == report["rows"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
