"""Grounded research-assistant orchestration.

:class:`ResearchAssistant` wires three real, non-fabricating components
together: PubMed retrieval (:mod:`.corpus`), TF-IDF ranking (:mod:`.retriever`)
and an optional LLM (:mod:`.llm`).  When an LLM is configured it produces a
strictly source-grounded answer with ``[n]`` citations; otherwise it returns a
deterministic retrieval-only evidence digest that says so explicitly.  The
module never invents biomedical claims, citations, PMIDs or answers.
"""
from __future__ import annotations

import logging
import re

from ..http_client import ProviderError
from .corpus import build_corpus
from .llm import LlmError, complete, llm_available
from .retriever import retrieve

logger = logging.getLogger("generx.ml.rag.assistant")

#: Maximum number of PubMed records pulled per question before ranking.
DEFAULT_MAX_RESULTS = 12
#: Questions longer than this are rejected outright.
MAX_QUESTION_LENGTH = 1000
#: Cap on caller-supplied extra context forwarded to the LLM.
MAX_EXTRA_CONTEXT = 4000

_SYSTEM_PROMPT = (
    "You are the GeneRx AI biomedical research assistant. "
    "Answer the user's question using ONLY the numbered sources provided. "
    "Every factual statement must be attributable to one of the sources and "
    "cited inline with its number, for example [1] or [2]. "
    "Do not use any outside knowledge, do not speculate, and never invent "
    "PMIDs, citations, statistics, drug names or study results. "
    "If the sources do not contain the answer, state explicitly that the "
    "retrieved evidence does not answer the question and briefly note what is "
    "missing. Be concise, factual and neutral."
)


def _llm_provider() -> str:
    """The configured provider name, or ``"none"`` outside Django."""
    try:
        from django.conf import settings

        return settings.LLM_CONFIG.get("provider", "none")
    except Exception:  # pragma: no cover - defensive (Django not configured)
        return "none"


def _rag_top_k() -> int:
    try:
        from django.conf import settings

        cfg = getattr(settings, "RAG_CONFIG", {}) or {}
        return int(cfg.get("top_k", 6))
    except Exception:  # pragma: no cover - defensive (Django not configured)
        return 6


class ResearchAssistant:
    """Retrieval-augmented research assistant.

    ``config`` may override ``max_results`` (PubMed fetch depth) and the
    chunking/retrieval keys ``chunk_size``/``chunk_overlap``/``top_k``.
    """

    def __init__(self, *, config: dict | None = None) -> None:
        self.config = dict(config or {})

    # ------------------------------------------------------------- helpers
    def _max_results(self) -> int:
        try:
            return max(1, int(self.config.get("max_results", DEFAULT_MAX_RESULTS)))
        except (TypeError, ValueError):
            return DEFAULT_MAX_RESULTS

    def _top_k(self, max_sources: int) -> int:
        configured = self.config.get("top_k", _rag_top_k())
        try:
            configured = int(configured)
        except (TypeError, ValueError):
            configured = 6
        return max(configured, int(max_sources))

    @staticmethod
    def _sanitise_question(question: str) -> str:
        if not isinstance(question, str):
            raise ValueError("The research question must be a string.")
        cleaned = re.sub(r"\s+", " ", question).strip()
        if not cleaned:
            raise ValueError("A non-empty research question is required.")
        if len(cleaned) > MAX_QUESTION_LENGTH:
            raise ValueError(
                f"The research question is too long ({len(cleaned)} characters); "
                f"the maximum is {MAX_QUESTION_LENGTH}."
            )
        return cleaned

    @staticmethod
    def _sources(ranked: list[dict], max_sources: int) -> list[dict]:
        sources = []
        for chunk in ranked[: max(0, int(max_sources))]:
            sources.append(
                {
                    "pmid": chunk.get("pmid", ""),
                    "title": chunk.get("title", ""),
                    "journal": chunk.get("journal", ""),
                    "date": chunk.get("date", ""),
                    "url": chunk.get("url", ""),
                    "snippet": chunk.get("text", ""),
                    "score": round(float(chunk.get("score", 0.0)), 4),
                }
            )
        return sources

    @staticmethod
    def _result(question, answer, answer_mode, sources, notes, corpus, llm_provider) -> dict:
        return {
            "question": question,
            "answer": answer,
            "answer_mode": answer_mode,
            "sources": sources,
            "notes": list(notes),
            "llm_provider": llm_provider,
            "retrieved_documents": len(corpus.get("documents", [])),
            "retrieved_chunks": len(corpus.get("chunks", [])),
        }

    @staticmethod
    def _retrieval_digest(sources: list[dict]) -> str:
        if not sources:
            return (
                "No grounded evidence could be retrieved for this question, so no "
                "answer is provided."
            )
        lines = [
            "Retrieval-only evidence digest — no LLM is configured, so GeneRx AI "
            "is showing the retrieved PubMed passages without generating an answer.",
            "",
        ]
        for index, source in enumerate(sources, start=1):
            lines.append(
                f"[{index}] {source['title']} — {source['journal']} ({source['date']})"
                f" · PMID {source['pmid']}"
            )
            if source["url"]:
                lines.append(f"    {source['url']}")
            lines.append(f"    {source['snippet']}")
            lines.append("")
        return "\n".join(lines).strip()

    def _llm_answer(self, question: str, sources: list[dict], extra_context: str) -> str:
        blocks = []
        for index, source in enumerate(sources, start=1):
            header = (
                f"[{index}] {source['title']} — {source['journal']} "
                f"({source['date']}); PMID {source['pmid']}; {source['url']}"
            )
            blocks.append(f"{header}\n{source['snippet']}")
        user_prompt = f"Question:\n{question}\n\nNumbered sources:\n" + "\n\n".join(blocks)

        extra = (extra_context or "").strip()
        if extra:
            user_prompt += (
                "\n\nAdditional factual context supplied by the platform (may be "
                "relevant to what the user is currently viewing):\n" + extra[:MAX_EXTRA_CONTEXT]
            )
        user_prompt += (
            "\n\nAnswer using only the numbered sources above and cite each claim "
            "with [n]. If the sources do not answer the question, say so explicitly."
        )
        return complete(_SYSTEM_PROMPT, user_prompt)

    # ---------------------------------------------------------------- ask
    def ask(self, question: str, *, max_sources: int = 6, extra_context: str = "") -> dict:
        """Answer ``question`` from real PubMed evidence.

        Returns a dict with keys ``question, answer, answer_mode, sources, notes,
        llm_provider, retrieved_documents, retrieved_chunks``.  Retrieval
        failures are reported via ``answer_mode="unavailable"`` rather than
        raised, so the platform can degrade visibly.
        """
        cleaned = self._sanitise_question(question)
        provider = _llm_provider()
        notes: list[str] = []

        try:
            corpus = build_corpus(cleaned, max_results=self._max_results())
        except ProviderError as exc:
            logger.warning("PubMed retrieval failed: %s", exc)
            return {
                "question": cleaned,
                "answer": (
                    "PubMed literature retrieval is currently unavailable, so no "
                    "evidence-grounded answer can be produced. " + str(exc)
                ),
                "answer_mode": "unavailable",
                "sources": [],
                "notes": [
                    "Retrieval failed: the PubMed provider could not be reached.",
                    str(exc),
                ],
                "llm_provider": provider,
                "retrieved_documents": 0,
                "retrieved_chunks": 0,
            }

        ranked = retrieve(cleaned, corpus["chunks"], top_k=self._top_k(max_sources))
        sources = self._sources(ranked, max_sources)

        notes.append(
            f"Retrieved {len(corpus['documents'])} PubMed document(s) and "
            f"{len(corpus['chunks'])} passage(s); ranked by TF-IDF similarity."
        )

        if llm_available() and sources:
            try:
                answer = self._llm_answer(cleaned, sources, extra_context)
                return self._result(cleaned, answer, "llm", sources, notes, corpus, provider)
            except LlmError as exc:
                logger.warning("LLM answer failed, falling back to retrieval: %s", exc)
                notes.append(
                    f"The configured LLM could not be used ({exc}); "
                    "returning a retrieval-only evidence digest instead."
                )

        if not llm_available():
            notes.append(
                f"No LLM is configured (LLM_PROVIDER={provider}); only retrieved "
                "evidence is shown and no generated answer is provided."
            )
        if not sources:
            notes.append(
                "No PubMed records with abstracts matched this question, so no "
                "evidence passages are available."
            )

        answer = self._retrieval_digest(sources)
        return self._result(cleaned, answer, "retrieval_only", sources, notes, corpus, provider)


def answer_question(question: str, **kwargs) -> dict:
    """Module-level convenience wrapper around :meth:`ResearchAssistant.ask`."""
    return ResearchAssistant().ask(question, **kwargs)
