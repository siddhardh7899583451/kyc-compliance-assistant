"""Unit tests for PolicyAssistant hybrid embedding fallback and citation invariants."""

from kyc_assistant.rag.assistant import PolicyAssistant


def test_policy_assistant_falls_back_to_bm25_when_embeddings_disabled():
    assistant = PolicyAssistant(embed_model="", api_base="")
    assert not assistant.hybrid_enabled
    ans = assistant.answer("How recent must proof of address be?")
    assert not ans.insufficient_evidence
    assert len(ans.citations) >= 1
    assert all(c.quote for c in ans.citations)


def test_policy_assistant_abstains_on_out_of_corpus_question():
    assistant = PolicyAssistant(embed_model="", api_base="")
    ans = assistant.answer("What is the weather forecast for Tokyo next Tuesday?")
    assert ans.insufficient_evidence
    assert ans.citations == ()
