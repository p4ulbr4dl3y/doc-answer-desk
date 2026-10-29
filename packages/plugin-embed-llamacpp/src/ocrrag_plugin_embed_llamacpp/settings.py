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
