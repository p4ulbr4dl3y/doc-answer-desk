"""Settings for the Giga-Embeddings plugin. Frozen, closed, no environment reads."""

from __future__ import annotations

from ocrrag_core import Spec

# Card of ai-sage/Giga-Embeddings-instruct-480M: instructions go to the query only.
DEFAULT_QUERY_INSTRUCTION = (
    "Instruct: Найди фрагмент документа, отвечающий на вопрос пользователя\nQuery: "
)


class GigaSettings(Spec):
    """Connection to `llama-server --embeddings --pooling mean`.

    `dim` is the declared vector size: a server that answers with another length is a
    misconfiguration, not something to truncate.
    """

    base_url: str = "http://127.0.0.1:8098"
    dim: int = 1024
    batch: int = 32
    timeout_s: float = 120.0
    query_instruction: str = DEFAULT_QUERY_INSTRUCTION
    api_key: str = ""
    # llama-server ignores the field, `giga-embeddings-mlx serve` requires it and 404s on a
    # mismatch, so it is empty by default and left out of the body when it is. Setting it
    # here is not free: `index_hash` hashes `stage.config` whole, so a spec that names a
    # model gets a namespace of its own - every other stage and option being equal - and
    # an index built before the change is not found again. Leave it empty for llama.cpp.
    model: str = ""
