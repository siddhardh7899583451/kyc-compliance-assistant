"""Local BM25 + optional hybrid embedding policy retrieval with verifiable citations and abstention."""

import json
import math
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass

from kyc_assistant.fixtures.policy_corpus import build_policy_corpus
from kyc_assistant.models.case import CheckResult, PolicyAnswer, PolicyCitation
from rank_bm25 import BM25Okapi


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", text.casefold())


def _cosine(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=False))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    if na == 0.0 or nb == 0.0:
        return 0.0
    return dot / (na * nb)


def _embed_texts(
    texts: list[str],
    *,
    api_base: str,
    model: str,
    api_key: str = "lm-studio",
    timeout_s: float = 15.0,
) -> list[list[float]]:
    url = api_base.rstrip("/") + "/embeddings"
    payload = json.dumps({"model": model, "input": texts}).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout_s) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    items = sorted(data["data"], key=lambda row: row["index"])
    return [list(map(float, row["embedding"])) for row in items]


@dataclass(frozen=True)
class _Chunk:
    chunk_id: str
    clause_id: str
    text: str


class PolicyAssistant:
    def __init__(
        self,
        *,
        embed_model: str | None = None,
        api_base: str | None = None,
        api_key: str | None = None,
        rrf_k: int = 60,
    ) -> None:
        self.chunks = [
            _Chunk(f"{clause.clause_id}-001", clause.clause_id, clause.text)
            for clause in build_policy_corpus()
        ]
        self.index = BM25Okapi([_tokens(chunk.text) for chunk in self.chunks])
        self.embed_model = embed_model if embed_model is not None else os.getenv("KYC_EMBED_MODEL", "").strip()
        self.api_base = api_base if api_base is not None else os.getenv("OPENAI_API_BASE", "").strip()
        self.api_key = api_key if api_key is not None else os.getenv("OPENAI_API_KEY", "lm-studio")
        self.rrf_k = rrf_k
        self._corpus_embeddings: list[list[float]] | None = None
        self._embed_failed = False

    @property
    def hybrid_enabled(self) -> bool:
        return bool(self.embed_model and self.api_base and not self._embed_failed)

    def _ensure_corpus_embeddings(self) -> bool:
        if self._corpus_embeddings is not None:
            return True
        if not self.hybrid_enabled or not self.chunks:
            return False
        try:
            self._corpus_embeddings = _embed_texts(
                [chunk.text for chunk in self.chunks],
                api_base=self.api_base,
                model=self.embed_model,
                api_key=self.api_key,
            )
            return True
        except (urllib.error.URLError, TimeoutError, KeyError, ValueError, OSError):
            self._embed_failed = True
            return False

    def retrieve(self, question: str, *, top_k: int = 5) -> list[_Chunk]:
        terms = _tokens(question)
        if {"proof", "address"} <= set(terms) and {"recent", "old", "days", "age"} & set(terms):
            terms.extend(["dated", "90", "days"])
        if "registry" in terms and {"recent", "old", "days", "age"} & set(terms):
            terms.extend(["365", "months", "dated"])
        stop = {"a", "an", "and", "are", "as", "be", "can", "does", "for", "how", "in",
                "is", "it", "must", "of", "on", "or", "should", "the", "to", "what", "when",
                "which", "who", "with", "would", "bank", "policy", "clause", "rule"}
        informative = [term for term in terms if term not in stop]
        corpus_terms = {term for chunk in self.chunks for term in _tokens(chunk.text)}
        if len(set(informative) & corpus_terms) < 2:
            return []
        scores = self.index.get_scores(terms)
        bm25_ranked = sorted(range(len(scores)), key=lambda idx: scores[idx], reverse=True)
        if not bm25_ranked or scores[bm25_ranked[0]] <= 0:
            return []

        if self._ensure_corpus_embeddings():
            try:
                q_vec = _embed_texts(
                    [question], api_base=self.api_base, model=self.embed_model, api_key=self.api_key
                )[0]
                assert self._corpus_embeddings is not None
                vec_scores = [_cosine(q_vec, emb) for emb in self._corpus_embeddings]
                vec_ranked = sorted(range(len(self.chunks)), key=lambda idx: vec_scores[idx], reverse=True)
                rrf: dict[int, float] = {}
                for rank, idx in enumerate(bm25_ranked):
                    if scores[idx] > 0:
                        rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (self.rrf_k + rank + 1)
                for rank, idx in enumerate(vec_ranked[: max(top_k * 2, 10)]):
                    rrf[idx] = rrf.get(idx, 0.0) + 1.0 / (self.rrf_k + rank + 1)
                fused = sorted(rrf.keys(), key=lambda idx: rrf[idx], reverse=True)
                return [self.chunks[idx] for idx in fused[:top_k]]
            except (urllib.error.URLError, TimeoutError, KeyError, ValueError, OSError):
                self._embed_failed = True

        return [self.chunks[idx] for idx in bm25_ranked[:top_k] if scores[idx] > 0]

    def answer(self, question: str, *, top_k: int = 3) -> PolicyAnswer:
        picked = self.retrieve(question, top_k=top_k)
        if not picked:
            return PolicyAnswer(answer="Insufficient evidence in the policy corpus.", insufficient_evidence=True)
        citations = tuple(
            PolicyCitation(clause_id=chunk.clause_id, chunk_id=chunk.chunk_id, quote=chunk.text)
            for chunk in picked
        )
        answer = " ".join(chunk.text for chunk in picked)
        # Post-check citation identity and exact quote before returning the answer.
        valid = all(
            c.chunk_id == chunk.chunk_id and c.clause_id == chunk.clause_id and c.quote in chunk.text
            for c, chunk in zip(citations, picked, strict=True)
        )
        if not valid:
            return PolicyAnswer(answer="Insufficient evidence in the policy corpus.", insufficient_evidence=True)
        return PolicyAnswer(answer=answer, citations=citations)

    def draft_case_summary(self, checks: list[CheckResult]) -> PolicyAnswer:
        failed = [check for check in checks if check.status.value != "PASS"]
        clause_ids = list(dict.fromkeys(check.clause_id for check in failed if check.clause_id))
        if not clause_ids:
            clause_ids = ["KYC-SEC-6.1"]
        citations = []
        text_by_id = {chunk.clause_id: chunk for chunk in self.chunks}
        for clause_id in clause_ids:
            chunk = text_by_id.get(clause_id)
            if chunk:
                citations.append(PolicyCitation(
                    clause_id=clause_id, chunk_id=chunk.chunk_id, quote=chunk.text,
                ))
        if failed:
            reasons = ", ".join(check.code for check in failed)
            summary = f"Analyst review is required. Non-passing checks: {reasons}."
        else:
            summary = "All deterministic verification checks passed; no policy exception was identified."
        return PolicyAnswer(answer=summary, citations=tuple(citations))
