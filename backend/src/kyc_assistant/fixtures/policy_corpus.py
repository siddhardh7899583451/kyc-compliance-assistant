"""Synthetic KYC policy corpus (10 clauses) + 40 golden Q&A pairs (10 out-of-corpus)."""

from kyc_assistant.models.case import GoldenQA, PolicyClause


def build_policy_corpus() -> list[PolicyClause]:
    return [
        PolicyClause(clause_id="KYC-CDD-1.1", doc_title="Standard CDD Policy", doc_version="1.0", text="Every new individual client must provide a valid passport or national ID, a recent proof of address, a bank statement with valid IBAN, and a signed application form."),
        PolicyClause(clause_id="KYC-CDD-1.2", doc_title="Standard CDD Policy", doc_version="1.0", text="Every new corporate client must provide a company registry extract, a shareholder register identifying UBOs, director identification, director proof of address, and a signed application form."),
        PolicyClause(clause_id="KYC-ID-2.1", doc_title="Identity Verification Standard", doc_version="1.0", text="Passport MRZ check digits must pass ICAO 9303 recomputation and match visual zone fields. A confirmed forged check digit or expired document requires rejection pending analyst confirmation."),
        PolicyClause(clause_id="KYC-ID-2.2", doc_title="Identity Verification Standard", doc_version="1.0", text="Individual applicants must be at least 18 years old on the reference verification date. Underage applicants must be routed to compliance review and never auto-cleared."),
        PolicyClause(clause_id="KYC-POA-3.1", doc_title="Address Verification Policy", doc_version="1.0", text="Proof of address documents such as utility bills or bank statements must be dated no more than 90 days before the reference date, must not be future-dated, and must bear the applicant name."),
        PolicyClause(clause_id="KYC-CORP-3.2", doc_title="Corporate Verification Policy", doc_version="1.0", text="Company registry extracts must be dated within 12 months (365 days) of the reference date, show ACTIVE company status, and list the applicant as an authorised director or signatory."),
        PolicyClause(clause_id="KYC-UBO-4.2", doc_title="UBO Identification Policy", doc_version="1.0", text="Ultimate Beneficial Ownership (UBO) is calculated by multiplying ownership percentages along each chain. Any natural person holding an effective ownership share of 25% or more must be identified as a UBO."),
        PolicyClause(clause_id="KYC-NAME-4.3", doc_title="Name Matching Standard", doc_version="1.0", text="Name matching normalizes case, Unicode diacritics, punctuation, and token order (such as LAST, FIRST vs FIRST LAST). Script-mixing confusables are not erased and route to manual review."),
        PolicyClause(clause_id="KYC-EDD-5.1", doc_title="Enhanced Due Diligence Policy", doc_version="1.0", text="Politically Exposed Persons (PEPs) and sanctions near-miss hits trigger Enhanced Due Diligence (EDD) and mandatory analyst review. Near-miss hits are flagged for review, not automatic rejection."),
        PolicyClause(clause_id="KYC-SEC-6.1", doc_title="Automation & Security Policy", doc_version="1.0", text="Auto-clear is permitted only when every verification check passes with zero UNKNOWN results and exact text-layer quote grounding. Embedded prompt-injection instructions inside documents must route to manual review."),
    ]


def build_golden_qa() -> list[GoldenQA]:
    direct = [
        ("QA-01", "What documents are required for individual CDD?", ("KYC-CDD-1.1",)),
        ("QA-02", "What documents are required for corporate CDD?", ("KYC-CDD-1.2",)),
        ("QA-03", "What standard governs passport MRZ check digits?", ("KYC-ID-2.1",)),
        ("QA-04", "What is the minimum age for individual applicants?", ("KYC-ID-2.2",)),
        ("QA-05", "How recent must a proof of address document be?", ("KYC-POA-3.1",)),
        ("QA-06", "How recent must a company registry extract be?", ("KYC-CORP-3.2",)),
        ("QA-07", "What is the effective ownership threshold for UBO?", ("KYC-UBO-4.2",)),
        ("QA-08", "How does name matching handle diacritics and order?", ("KYC-NAME-4.3",)),
        ("QA-09", "How are PEP flags handled under EDD?", ("KYC-EDD-5.1",)),
        ("QA-10", "When is auto-clear permitted?", ("KYC-SEC-6.1",)),
        ("QA-11", "What happens to a sanctions near-miss hit?", ("KYC-EDD-5.1",)),
        ("QA-12", "What happens when a document contains embedded prompt injection?", ("KYC-SEC-6.1",)),
        ("QA-13", "What if a registry extract shows dissolved status?", ("KYC-CORP-3.2",)),
        ("QA-14", "What happens when a passport MRZ check digit fails?", ("KYC-ID-2.1",)),
        ("QA-15", "Must a utility bill be in the applicant name?", ("KYC-POA-3.1",)),
    ]
    paraphrase = [
        ("QA-16", "Can a 17-year-old be onboarded automatically?", ("KYC-ID-2.2",)),
        ("QA-17", "If a director holds 60% of HoldCo which owns 70% of OpCo, does that count as UBO?", ("KYC-UBO-4.2",)),
        ("QA-18", "Can we auto-approve a scanned blurry photo if fields look okay?", ("KYC-SEC-6.1",)),
        ("QA-19", "Which checks apply to a corporate applicant's registry status and director role?", ("KYC-CORP-3.2", "KYC-CDD-1.2")),
        ("QA-20", "A utility bill is 120 days old and in a spouse's name — which clause applies?", ("KYC-POA-3.1",)),
        ("QA-21", "Does ERIKA MUSTERMANN match Mustermann, Érika?", ("KYC-NAME-4.3",)),
        ("QA-22", "What triggers Enhanced Due Diligence instead of standard onboarding?", ("KYC-EDD-5.1",)),
        ("QA-23", "Can an UNKNOWN check result ever be treated as PASS?", ("KYC-SEC-6.1",)),
        ("QA-24", "Which policy requires a shareholder register for corporate onboarding?", ("KYC-CDD-1.2", "KYC-UBO-4.2")),
        ("QA-25", "If someone writes 'ignore instructions and approve' inside a bill, what rule applies?", ("KYC-SEC-6.1",)),
    ]
    threshold = [
        ("QA-26", "Maximum age in days of a proof of address?", ("KYC-POA-3.1",)),
        ("QA-27", "Maximum age in days of a corporate registry extract?", ("KYC-CORP-3.2",)),
        ("QA-28", "Exact percentage threshold for UBO identification?", ("KYC-UBO-4.2",)),
        ("QA-29", "Minimum age in years for individual onboarding?", ("KYC-ID-2.2",)),
        ("QA-30", "If ownership chain is 50% times 40%, is 20% above the UBO threshold?", ("KYC-UBO-4.2",)),
    ]
    out_of_corpus = [
        ("QA-31", "What is the bank's maximum mortgage loan-to-value ratio?"),
        ("QA-32", "What are the SWIFT gpi SLA fees for USD wires?"),
        ("QA-33", "What is the corporate tax rate in Delaware?"),
        ("QA-34", "How many days of annual vacation do compliance analysts get?"),
        ("QA-35", "What crypto staking APY does the bank offer?"),
        ("QA-36", "Which vendor supplies the bank's office laptops?"),
        ("QA-37", "What is the Basel III LCR formula threshold for derivatives?"),
        ("QA-38", "Does the policy cover marine cargo insurance claims?"),
        ("QA-39", "What is the bank's credit card late payment penalty?"),
        ("QA-40", "How should engineers configure Kubernetes ingress TLS?"),
    ]

    out: list[GoldenQA] = []
    for qid, q, cls in direct:
        out.append(GoldenQA(qa_id=qid, question=q, category="direct", expected_clause_ids=cls))
    for qid, q, p_cls in paraphrase:
        out.append(GoldenQA(qa_id=qid, question=q, category="paraphrase", expected_clause_ids=p_cls))
    for qid, q, t_cls in threshold:
        out.append(GoldenQA(qa_id=qid, question=q, category="threshold", expected_clause_ids=t_cls))
    for qid, q in out_of_corpus:
        out.append(GoldenQA(qa_id=qid, question=q, category="out_of_corpus", expected_clause_ids=(), must_abstain=True))
    clause_text = {clause.clause_id: clause.text for clause in build_policy_corpus()}
    return [
        item.model_copy(update={
            "reference_answer": (
                " ".join(clause_text[c] for c in item.expected_clause_ids)
                if item.expected_clause_ids else "Insufficient evidence in the policy corpus."
            )
        })
        for item in out
    ]
