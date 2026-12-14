"""Evidence-corpus construction for the RAG research assistant.

The corpus is built **only** from real PubMed records retrieved at call time
through :class:`ml.data.providers.PubMedProvider`.  Nothing here invents a
citation, an abstract or a PMID: documents without an abstract are dropped and
provider outages propagate as :class:`ml.http_client.ProviderError` so callers
can degrade visibly instead of showing fabricated evidence.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone

from ..data.providers import PubMedProvider

logger = logging.getLogger("generx.ml.rag.corpus")

#: Defaults mirror ``config.settings.RAG_CONFIG`` so the module also works when
#: imported outside of a configured Django process.
_DEFAULT_CHUNK_SIZE = 320
_DEFAULT_CHUNK_OVERLAP = 60


def _pubmed_config() -> dict:
    """Return the ``EXTERNAL_APIS['pubmed']`` block, or ``{}`` outside Django."""
    try:
        from django.conf import settings

        return dict(getattr(settings, "EXTERNAL_APIS", {}).get("pubmed", {}) or {})
    except Exception:  # pragma: no cover - defensive (Django not configured)
        return {}


def _rag_config() -> dict:
    """Return chunking defaults, falling back to the built-in values."""
    chunk_size = _DEFAULT_CHUNK_SIZE
    chunk_overlap = _DEFAULT_CHUNK_OVERLAP
    try:
        from django.conf import settings

        cfg = getattr(settings, "RAG_CONFIG", {}) or {}
        chunk_size = int(cfg.get("chunk_size", chunk_size))
        chunk_overlap = int(cfg.get("chunk_overlap", chunk_overlap))
    except Exception:  # pragma: no cover - defensive (Django not configured)
        pass
    return {"chunk_size": chunk_size, "chunk_overlap": chunk_overlap}


def _provider() -> PubMedProvider:
    """Instantiate a PubMedProvider from the platform configuration."""
    cfg = _pubmed_config()
    kwargs: dict = {}
    if cfg.get("api_key"):
        kwargs["api_key"] = cfg["api_key"]
    if cfg.get("email"):
        kwargs["email"] = cfg["email"]
    if cfg.get("base_url"):
        kwargs["base_url"] = cfg["base_url"]
    return PubMedProvider(**kwargs)


#: Filler words that make a natural-language question return nothing from
#: PubMed's relevance search (``"What is the mechanism of action of statins?"``
#: yields zero ids, while ``"mechanism action statins"`` returns records).
_QUERY_STOPWORDS = {
    "what", "is", "are", "was", "were", "the", "a", "an", "of", "in", "on",
    "to", "for", "how", "does", "do", "did", "why", "when", "where", "which",
    "who", "whom", "whose", "and", "or", "but", "with", "without", "by", "be",
    "been", "being", "can", "could", "should", "would", "will", "shall", "may",
    "might", "must", "it", "its", "that", "this", "these", "those", "there",
    "here", "about", "into", "than", "then", "so", "such", "as", "at", "from",
    "explain", "tell", "me", "give", "please", "between", "relation",
    "relationship", "role", "use", "used", "using", "vs", "versus",
}

#: A biomedical token: letters/digits/hyphens (``CYP2D6``, ``BRCA1``, ``IL-6``).
_TOKEN_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9\-]*")


def _simplify_query(query: str) -> str:
    """Reduce a natural-language question to PubMed-friendly keywords.

    Stopwords and punctuation are stripped while alphanumeric biomedical tokens
    are preserved.  If every token is a stopword the original tokens are used so
    the search still runs instead of silently returning nothing.
    """
    tokens = _TOKEN_RE.findall(query or "")
    keywords = [t for t in tokens if t.lower() not in _QUERY_STOPWORDS and len(t) > 1]
    if not keywords:
        keywords = [t for t in tokens if len(t) > 1]
    return " ".join(keywords)


def fetch_documents(query: str, *, max_results: int = 12) -> list[dict]:
    """Retrieve real PubMed documents for ``query``.

    Returns a list of ``{pmid, title, journal, date, authors, url, abstract}``
    dictionaries.  Records without an abstract are skipped (there is nothing to
    ground an answer on).  Any PubMed failure propagates as
    :class:`ProviderError` — the caller decides how to degrade.
    """
    term = _simplify_query(query)
    if not term:
        term = (query or "").strip()
    if not term:
        return []
    provider = _provider()
    pmids = provider.search_ids(term, retmax=max(1, int(max_results)))
    if not pmids:
        return []

    summaries = {row.get("pmid"): row for row in provider.summaries(pmids)}
    abstracts = {
        pmid: (text or "").strip()
        for pmid, text in (provider.abstracts(pmids) or {}).items()
    }

    documents: list[dict] = []
    for pmid in pmids:
        abstract = (abstracts.get(pmid) or "").strip()
        if not abstract:
            continue
        summary = summaries.get(pmid) or {}
        documents.append(
            {
                "pmid": pmid,
                "title": summary.get("title", ""),
                "journal": summary.get("journal", ""),
                "date": summary.get("date", ""),
                "authors": summary.get("authors", []),
                "url": summary.get("url") or f"https://pubmed.ncbi.nlm.nih.gov/{pmid}/",
                "abstract": abstract,
            }
        )
    return documents


def chunk_documents(documents, chunk_size: int | None = None, overlap: int | None = None) -> list[dict]:
    """Split document abstracts into overlapping character chunks.

    Returns ``{id, pmid, title, url, journal, date, text, position}`` per chunk.
    """
    defaults = _rag_config()
    if chunk_size is None:
        chunk_size = defaults["chunk_size"]
    if overlap is None:
        overlap = defaults["chunk_overlap"]

    chunk_size = max(1, int(chunk_size))
    overlap = max(0, int(overlap))
    if overlap >= chunk_size:
        overlap = chunk_size - 1
    step = max(1, chunk_size - overlap)

    chunks: list[dict] = []
    for document in documents or []:
        text = (document.get("abstract") or "").strip()
        if not text:
            continue
        pmid = document.get("pmid", "")
        position = 0
        start = 0
        while start < len(text):
            piece = text[start:start + chunk_size].strip()
            if piece:
                chunks.append(
                    {
                        "id": f"{pmid}:{position}",
                        "pmid": pmid,
                        "title": document.get("title", ""),
                        "url": document.get("url", ""),
                        "journal": document.get("journal", ""),
                        "date": document.get("date", ""),
                        "text": piece,
                        "position": position,
                    }
                )
                position += 1
            start += step
    return chunks


def build_corpus(query: str, *, max_results: int = 12) -> dict:
    """Retrieve documents and chunk them into a RAG evidence corpus.

    Returns ``{query, documents, chunks, retrieved_at}``.
    """
    documents = fetch_documents(query, max_results=max_results)
    chunks = chunk_documents(documents)
    return {
        "query": (query or "").strip(),
        "documents": documents,
        "chunks": chunks,
        "retrieved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
