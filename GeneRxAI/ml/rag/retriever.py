"""TF-IDF retrieval over the evidence corpus.

Retrieval uses scikit-learn's :class:`~sklearn.feature_extraction.text.TfidfVectorizer`
(word and character n-grams with sublinear term frequency) so no external
embedding service or third-party dependency is required.  Ranking is by cosine
similarity between the question and each chunk.
"""
from __future__ import annotations

import logging

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity
from sklearn.pipeline import FeatureUnion

logger = logging.getLogger("generx.ml.rag.retriever")

_DEFAULT_TOP_K = 6


def _rag_top_k() -> int:
    """Retrieval depth from ``settings.RAG_CONFIG['top_k']`` (default 6)."""
    try:
        from django.conf import settings

        cfg = getattr(settings, "RAG_CONFIG", {}) or {}
        return int(cfg.get("top_k", _DEFAULT_TOP_K))
    except Exception:  # pragma: no cover - defensive (Django not configured)
        return _DEFAULT_TOP_K


def _build_vectorizer() -> FeatureUnion:
    """Word (1–2 gram) + character (3–5 gram) TF-IDF, sublinear TF."""
    word = TfidfVectorizer(
        lowercase=True,
        ngram_range=(1, 2),
        sublinear_tf=True,
        stop_words="english",
        min_df=1,
        max_features=20000,
    )
    char = TfidfVectorizer(
        lowercase=True,
        analyzer="char_wb",
        ngram_range=(3, 5),
        sublinear_tf=True,
        min_df=1,
        max_features=20000,
    )
    return FeatureUnion([("word", word), ("char", char)])


class TfidfRetriever:
    """Rank corpus chunks against a question using TF-IDF cosine similarity."""

    def __init__(self) -> None:
        self._vectorizer: FeatureUnion | None = None
        self._matrix = None
        self._chunks: list[dict] = []

    def fit(self, chunks) -> "TfidfRetriever":
        """Index ``chunks``.  An empty (or all-empty) corpus yields no index."""
        self._chunks = list(chunks or [])
        self._vectorizer = None
        self._matrix = None
        if not self._chunks:
            return self
        texts = [(chunk.get("text") or "") for chunk in self._chunks]
        if not any(text.strip() for text in texts):
            return self
        vectorizer = _build_vectorizer()
        try:
            matrix = vectorizer.fit_transform(texts)
        except ValueError:  # e.g. empty vocabulary for degenerate input
            logger.warning("TF-IDF fit produced an empty vocabulary; retrieval disabled")
            return self
        self._vectorizer = vectorizer
        self._matrix = matrix
        return self

    def search(self, question: str, top_k: int | None = None) -> list[dict]:
        """Return the ``top_k`` best-matching chunks with a ``score`` field.

        Returns ``[]`` when the corpus is empty or the index could not be built.
        """
        if self._vectorizer is None or self._matrix is None or not self._chunks:
            return []
        text = (question or "").strip()
        if not text:
            return []

        if top_k is None:
            top_k = _rag_top_k()
        try:
            top_k = int(top_k)
        except (TypeError, ValueError):
            top_k = _rag_top_k()
        if top_k <= 0:
            return []

        try:
            query_vector = self._vectorizer.transform([text])
            similarities = cosine_similarity(query_vector, self._matrix)[0]
        except Exception:  # pragma: no cover - defensive
            logger.warning("TF-IDF query failed for question of length %s", len(text))
            return []

        order = sorted(range(len(self._chunks)), key=lambda i: float(similarities[i]), reverse=True)
        results: list[dict] = []
        for index in order[:top_k]:
            chunk = dict(self._chunks[index])
            chunk["score"] = float(similarities[index])
            results.append(chunk)
        return results


def retrieve(question: str, chunks, top_k: int | None = None) -> list[dict]:
    """Convenience wrapper: fit a :class:`TfidfRetriever` and search once."""
    return TfidfRetriever().fit(chunks).search(question, top_k=top_k)
