"""GeneRx AI retrieval-augmented research assistant.

A standalone, dependency-light RAG engine that grounds every answer in real
PubMed literature:

* :func:`answer_question` — one-shot helper;
* :class:`ResearchAssistant` — configurable orchestrator.

When an LLM is configured it produces a grounded answer with ``[n]`` citations;
otherwise it returns a deterministic retrieval-only evidence digest.  Nothing is
ever fabricated.
"""
from __future__ import annotations

from .assistant import ResearchAssistant, answer_question

__all__ = ["answer_question", "ResearchAssistant"]
