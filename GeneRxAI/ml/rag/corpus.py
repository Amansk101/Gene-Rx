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
import urllib.parse
import urllib.request
from datetime import datetime, timezone

from ..data.providers import PubMedProvider
from ..http_client import ProviderError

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


_FIELD_LABEL = re.compile(r"^[A-Z]{2,4}\s*-")


def _extract_abstract(record: str) -> str:
    """Pull the ``AB`` field text out of a MEDLINE record."""
    parts: list[str] = []
    capturing = False
    for line in record.splitlines():
        if line.startswith("AB  - "):
            capturing = True
            parts.append(line[6:].strip())
        elif capturing:
            if _FIELD_LABEL.match(line):
                break
            parts.append(line.strip())
    return " ".join(part for part in parts if part).strip()


def _fetch_medline_abstracts(provider: PubMedProvider, pmids: list[str]) -> dict[str, str]:
    """Fallback abstract fetch in MEDLINE format, keyed by PMID.

    ``PubMedProvider.abstracts`` requests NCBI's abstract-text format, whose
    ``PMID:`` marker does not match the MEDLINE ``PMID- `` convention the
    provider parses; this mirrors the provider's own request against the same
    endpoint/credentials but with ``rettype=medline`` so real abstracts are
    still returned.  Raises :class:`ProviderError` if the endpoint is down.
    """
    if not pmids:
        return {}
    params: dict = {
        "db": "pubmed",
        "id": ",".join(pmids),
        "retmode": "text",
        "rettype": "medline",
        "tool": "GeneRxAI",
    }
    if provider.api_key:
        params["api_key"] = provider.api_key
    if provider.email:
        params["email"] = provider.email
    url = f"{provider.base_url}/efetch.fcgi?{urllib.parse.urlencode(params)}"
    request = urllib.request.Request(url, headers={"User-Agent": "GeneRxAI/1.0"})
    try:
        with urllib.request.urlopen(request, timeout=45) as response:
            text = response.read().decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001 - surface as a provider failure
        raise ProviderError("PubMed", f"Abstract retrieval failed: {exc}") from exc

    abstracts: dict[str, str] = {}
    current: str | None = None
    buffer: list[str] = []
    for line in text.splitlines():
        if line.startswith("PMID- "):
            if current:
                abstracts[current] = _extract_abstract("\n".join(buffer))
            current = line.replace("PMID- ", "").strip()
            buffer = []
        else:
            buffer.append(line)
    if current:
        abstracts[current] = _extract_abstract("\n".join(buffer))
    return abstracts


def fetch_documents(query: str, *, max_results: int = 12) -> list[dict]:
    """Retrieve real PubMed documents for ``query``.

    Returns a list of ``{pmid, title, journal, date, authors, url, abstract}``
    dictionaries.  Records without an abstract are skipped (there is nothing to
    ground an answer on).  Any PubMed failure propagates as
    :class:`ProviderError` — the caller decides how to degrade.
    """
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
    missing = [pmid for pmid in pmids if not abstracts.get(pmid)]
    if missing:
        try:
            for pmid, text in _fetch_medline_abstracts(provider, missing).items():
                if text:
                    abstracts.setdefault(pmid, text)
        except ProviderError as exc:  # keep whatever the provider already returned
            logger.warning("MEDLINE abstract fallback failed: %s", exc)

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
