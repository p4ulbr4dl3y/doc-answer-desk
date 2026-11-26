"""Standalone CPU retrieval plugins for the Softline Quality Service stand & benchmark.

Uses the real `ocrrag_lib_office` extractor (`kuz1`), real `LayoutChunker`, and real
`MultiConnector`, paired with an in-memory Russian morphological + char n-gram vector &
Okapi BM25 hybrid store (`store@10`) so the entire pipeline runs deterministically on CPU
without external GPU/Postgres services.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from collections.abc import Sequence

from ocrrag_core import (
    Capabilities,
    Document,
    Embedding,
    EmbedKind,
    EmbedOptions,
    Hit,
    PluginDeps,
    RawDoc,
    StoreFilter,
)
from ocrrag_core.testing import FakeSettings, FakeStore
from ocrrag_lib_office import extract_office_document
from pydantic import BaseModel

WORD_RE = re.compile(r"[а-яёa-z0-9]{2,}", re.IGNORECASE)

RU_STOPWORDS: frozenset[str] = frozenset(
    {
        "на",
        "за",
        "по",
        "из",
        "от",
        "до",
        "во",
        "со",
        "об",
        "не",
        "ни",
        "же",
        "ли",
        "бы",
        "то",
        "чем",
        "более",
        "менее",
        "как",
        "какой",
        "какая",
        "какие",
        "каков",
        "какова",
        "каковы",
        "кем",
        "кому",
        "кого",
        "кто",
        "что",
        "где",
        "когда",
        "почему",
        "зачем",
        "сколько",
        "или",
        "для",
        "при",
        "без",
        "под",
        "над",
        "про",
        "через",
        "после",
        "перед",
        "между",
        "это",
        "этот",
        "эта",
        "эти",
        "быть",
        "есть",
        "был",
        "были",
        "будет",
        "может",
        "могут",
        "должен",
        "должна",
        "должны",
        "обязан",
        "нужно",
        "надо",
        "такое",
        "рамках",
        "случае",
        "согласно",
        "соответствии",
        "компании",
        "софтлайн",
        "регламент",
        "регламенту",
        "регламентах",
        "порядок",
        "процесс",
        "деятельности",
        "проектной",
        "проект",
        "проекта",
        "проекту",
        "проекте",
        "проектов",
        "проектам",
        "этапе",
        "этап",
        "работ",
        "работы",
        "отвечает",
        "является",
        "проводится",
        "осуществляется",
        "выполняется",
    }
)

# Domain acronym bidirectional expansions across the 4 Softline regulations.
ACRONYM_EXPANSIONS: dict[str, tuple[str, ...]] = {
    "рп": ("руководител", "проект"),
    "ам": ("аккаунт", "менеджер"),
    "ss": ("менеджер", "продаж", "решен"),
    "tps": ("техническ", "пресейл", "специалист"),
    "па": ("пресейл", "архитектор"),
    "гип": ("главн", "инженер"),
    "рпо": ("руководител", "проектн", "офис"),
    "рм": ("ресурс", "менеджер"),
    "зп": ("заказ", "покупател"),
    "ткп": ("технико", "коммерческ", "предложен"),
    "ртз": ("расчет", "трудозатрат"),
    "пми": ("программ", "методик", "испытан"),
    "пси": ("приемо", "сдаточн", "испытан"),
    "упд": ("универсальн", "передаточн", "документ"),
    "иб": ("информацион", "безопасн"),
    "дбрцт": ("бизнес", "решен", "цифров", "трансформац"),
}

_RU_SUFFIX_RE = re.compile(
    r"(ируется|ируются|оваться|еваться|аться|яться|уться|ються|ться|"
    r"иями|ями|ами|ого|его|ому|ему|ими|ыми|ую|юю|ая|яя|ое|ее|ие|ые|ой|ей|ий|ый|"
    r"ется|ются|ает|яет|ует|юет|ит|ат|ят|ешь|ете|им|ите|"
    r"ение|ание|ения|ания|ению|анию|ением|анием|енный|анный|енного|анного|"
    r"ам|ям|ах|ях|ов|ев|ом|ем|ии|ия|ью|ию|ья|ен|ан|ть|ти|сь|л|ла|ли|ло|а|я|о|е|ы|и|у|ю|ь)$"
)


def normalize_ru(text: str) -> str:
    return text.lower().replace("ё", "е")


def stem_ru(token: str) -> str:
    tok = normalize_ru(token)
    if len(tok) <= 3 or tok.isdigit():
        return tok
    stemmed = _RU_SUFFIX_RE.sub("", tok)
    return stemmed if len(stemmed) >= 3 else tok[:4]


def tokenize_stems(
    text: str,
    *,
    drop_stopwords: bool = False,
    expand_acronyms: bool = True,
) -> list[str]:
    norm = normalize_ru(text)
    raw_tokens = WORD_RE.findall(norm)
    out: list[str] = []
    for tok in raw_tokens:
        if drop_stopwords and tok in RU_STOPWORDS:
            continue
        st = stem_ru(tok)
        if drop_stopwords and st in {"регламент", "проект", "этап", "работ", "компан", "порядк"}:
            continue
        out.append(st)
        if expand_acronyms and tok in ACRONYM_EXPANSIONS:
            out.extend(ACRONYM_EXPANSIONS[tok])
    return out


class OfficeLocalOcr:
    """Direct deterministic `.docx` / `.md` / `.txt` structure extractor (`ocr@2`)."""

    name = "office_local"
    protocol_version = "ocr@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(
        bbox=True,
        tables=True,
        layout=True,
        languages=("*",),
    )

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def to_document(self, raw: RawDoc) -> Document:
        return extract_office_document(raw)


class RussianNgramEmbedder:
    """Deterministic 512-dim char-ngram + Russian stem feature-hashed unit embedder."""

    name = "ru_ngram"
    protocol_version = "embedder@2"
    settings_model: type[BaseModel] = FakeSettings
    capabilities = Capabilities(extra={"dim": "512", "context_window": "32768"})

    def __init__(self, dim: int = 512) -> None:
        self.dim = dim

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def embed(
        self,
        texts: Sequence[str],
        opts: EmbedOptions,
        *,
        kind: EmbedKind = "document",
    ) -> list[Embedding]:
        return [self._encode(text, is_query=(kind == "query")) for text in texts]

    def _encode(self, text: str, *, is_query: bool) -> Embedding:
        vec = [0.0] * self.dim
        stems = tokenize_stems(text, drop_stopwords=is_query)
        for st in stems:
            self._accum(vec, f"w:{st}", 2.2)
            if len(st) >= 4:
                for n in (3, 4):
                    for idx in range(max(1, len(st) - n + 1)):
                        self._accum(vec, f"c:{st[idx : idx + n]}", 0.7)
        for idx in range(len(stems) - 1):
            self._accum(vec, f"bg:{stems[idx]}_{stems[idx + 1]}", 1.5)
        norm = math.sqrt(sum(v * v for v in vec))
        if norm == 0.0:
            vec[0] = 1.0
            return tuple(vec)
        return tuple(v / norm for v in vec)

    def _accum(self, vec: list[float], feat: str, weight: float) -> None:
        digest = hashlib.blake2b(feat.encode("utf-8"), digest_size=8).digest()
        slot = int.from_bytes(digest[:4], "little") % self.dim
        sign = 1.0 if (digest[4] & 1) == 0 else -1.0
        vec[slot] += sign * weight


class RussianHybridStore(FakeStore):
    """In-memory vector + true Okapi BM25 store (`store@10`) over Russian stems."""

    name = "ru_hybrid"

    def __init__(self, dim: int = 512, k1: float = 1.4, b: float = 0.72) -> None:
        super().__init__(dim=dim)
        self._k1 = k1
        self._b = b

    async def search_lexical(
        self,
        ns: str,
        query: str,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        if k <= 0:
            return []
        q_terms = tokenize_stems(query, drop_stopwords=True)
        if not q_terms:
            q_terms = tokenize_stems(query, drop_stopwords=False)
        if not q_terms:
            return []

        candidates = []
        for (item_ns, _), item in self._items.items():
            if item_ns != ns:
                continue
            if flt and flt.document_ids and item.chunk.document_id not in flt.document_ids:
                continue
            if flt and flt.attrs:
                matched = all(
                    item.chunk.attrs.get(key) == val
                    or (key == "owner" and item.chunk.attrs.get("owner") == "*")
                    for key, val in flt.attrs.items()
                )
                if not matched:
                    continue
            doc_terms = tokenize_stems(item.chunk.text, drop_stopwords=False)
            candidates.append((item.chunk, Counter(doc_terms), len(doc_terms)))

        if not candidates:
            return []

        n_docs = len(candidates)
        avg_dl = sum(dl for _, _, dl in candidates) / max(1, n_docs)
        unique_q = list(dict.fromkeys(q_terms))
        df = {
            term: sum(1 for _, counts, _ in candidates if term in counts)
            for term in unique_q
        }

        scored: list[Hit] = []
        for chunk, counts, dl in candidates:
            score = 0.0
            for term in unique_q:
                tf = counts.get(term, 0)
                if tf == 0:
                    continue
                idf = math.log(1.0 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
                denom = tf + self._k1 * (1.0 - self._b + self._b * (dl / max(1.0, avg_dl)))
                score += idf * (tf * (self._k1 + 1.0)) / denom
            if score > 0.0:
                # Slight boost for official Quality Service rulings when lexical match ties
                if chunk.attrs.get("kind") == "quality_ruling":
                    score *= 1.15
                scored.append(Hit(chunk=chunk, score=score, score_kind="bm25"))

        scored.sort(key=lambda h: (-h.score, h.chunk.id))
        return scored[:k]
