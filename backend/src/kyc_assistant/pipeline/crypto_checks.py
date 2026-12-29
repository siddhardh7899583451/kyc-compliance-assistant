"""Pure deterministic ICAO 9303 MRZ, IBAN mod-97, BIC, name, and date helpers."""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from difflib import SequenceMatcher

IBAN_LENGTHS: dict[str, int] = {
    "DE": 22, "GB": 22, "FR": 27, "NL": 18, "ES": 24, "IT": 27, "BE": 16, "CH": 21,
}
_BIC_RE = re.compile(r"^[A-Z]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_WEIGHTS = (7, 3, 1)
_TRANSLITERATION = str.maketrans({
    "ß": "ss", "ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "œ": "oe", "Œ": "OE",
    "ł": "l", "Ł": "L", "đ": "d", "Đ": "D", "þ": "th", "Þ": "TH",
})


def mrz_char_value(ch: str) -> int:
    if ch == "<":
        return 0
    if ch.isdigit():
        return int(ch)
    if "A" <= ch <= "Z":
        return ord(ch) - 55
    raise ValueError(f"Invalid MRZ character: {ch!r}")


def compute_mrz_check_digit(field: str) -> str:
    total = sum(mrz_char_value(ch) * _WEIGHTS[i % 3] for i, ch in enumerate(field.upper()))
    return str(total % 10)


def build_td3_mrz(
    *,
    issuing_country: str,
    surname: str,
    given_names: str,
    passport_number: str,
    nationality: str,
    dob: date,
    sex: str,
    expiry: date,
    tamper_doc_cd: bool = False,
) -> tuple[str, str]:
    """Build a valid 2x44 ICAO 9303 TD3 passport MRZ (optionally tampering doc check digit)."""
    def mrz_name(value: str) -> str:
        normalized = unicodedata.normalize("NFKD", value)
        ascii_name = normalized.encode("ascii", "ignore").decode("ascii")
        return re.sub(r"[^A-Z<]", "<", ascii_name.upper()).strip("<")

    name_part = f"{mrz_name(surname)}<<{mrz_name(given_names).replace(' ', '<')}"
    line1 = f"P<{issuing_country[:3].upper()}{name_part}".ljust(44, "<")[:44]

    doc_num = passport_number.upper().ljust(9, "<")[:9]
    doc_cd = compute_mrz_check_digit(doc_num)
    if tamper_doc_cd:
        doc_cd = str((int(doc_cd) + 1) % 10)
    dob_str = dob.strftime("%y%m%d")
    dob_cd = compute_mrz_check_digit(dob_str)
    exp_str = expiry.strftime("%y%m%d")
    exp_cd = compute_mrz_check_digit(exp_str)
    optional = "<" * 14
    opt_cd = compute_mrz_check_digit(optional)
    composite_src = doc_num + doc_cd + dob_str + dob_cd + exp_str + exp_cd + optional + opt_cd
    comp_cd = compute_mrz_check_digit(composite_src)
    line2 = f"{doc_num}{doc_cd}{nationality[:3].upper()}{dob_str}{dob_cd}{sex[:1].upper()}{exp_str}{exp_cd}{optional}{opt_cd}{comp_cd}"
    return line1, line2


def verify_td3_mrz(line1: str, line2: str) -> tuple[bool, list[str]]:
    """Verify TD3 MRZ length and all ICAO 9303 check digits."""
    errs: list[str] = []
    l1, l2 = line1.strip().upper(), line2.strip().upper()
    if len(l1) != 44 or len(l2) != 44:
        return False, [f"Invalid TD3 MRZ lengths: {len(l1)}, {len(l2)} (expected 44, 44)"]

    checks = [
        ("document_number", l2[0:9], l2[9]),
        ("date_of_birth", l2[13:19], l2[19]),
        ("expiry_date", l2[21:27], l2[27]),
        ("optional_data", l2[28:42], l2[42]),
        ("composite", l2[0:10] + l2[13:20] + l2[21:43], l2[43]),
    ]
    for label, field, printed in checks:
        expected = compute_mrz_check_digit(field)
        if printed != expected:
            errs.append(f"MRZ {label} check digit mismatch: printed={printed}, expected={expected}")
    return len(errs) == 0, errs


def parse_td3_mrz_fields(line1: str, line2: str) -> dict[str, str]:
    """Parse key visual-comparison fields from TD3 MRZ lines."""
    l1, l2 = line1.strip().upper(), line2.strip().upper()
    names_raw = l1[5:].split("<<", 1)
    surname = names_raw[0].replace("<", " ").strip()
    given = names_raw[1].replace("<", " ").strip() if len(names_raw) > 1 else ""
    dob_yy, exp_yy = int(l2[13:15]), int(l2[21:23])
    dob_year = 1900 + dob_yy if dob_yy >= 30 else 2000 + dob_yy
    exp_year = 2000 + exp_yy
    return {
        "document_number": l2[0:9].replace("<", ""),
        "surname": surname,
        "given_names": given,
        "nationality": l2[10:13].replace("<", ""),
        "date_of_birth": f"{dob_year:04d}-{l2[15:17]}-{l2[17:19]}",
        "sex": l2[20],
        "expiry_date": f"{exp_year:04d}-{l2[23:25]}-{l2[25:27]}",
    }


def build_valid_iban(country_code: str, bban: str) -> str:
    cc = country_code.upper()
    clean = bban.replace(" ", "").upper()
    rearranged = f"{clean}{cc}00"
    num = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    return f"{cc}{98 - (int(num) % 97):02d}{clean}"


def is_valid_iban(iban: str | None) -> bool:
    if not iban:
        return False
    clean = iban.replace(" ", "").upper()
    if len(clean) < 15 or len(clean) > 34 or not clean.isalnum():
        return False
    cc = clean[:2]
    if not cc.isalpha() or not clean[2:4].isdigit():
        return False
    exp_len = IBAN_LENGTHS.get(cc)
    if exp_len is not None and len(clean) != exp_len:
        return False
    rearranged = clean[4:] + clean[:4]
    num = "".join(str(ord(c) - 55) if c.isalpha() else c for c in rearranged)
    return int(num) % 97 == 1


def is_valid_bic(bic: str | None) -> bool:
    return bool(bic and _BIC_RE.match(bic.strip().upper()))


def normalize_name(name: str) -> str:
    """Normalize accents, case, punctuation, and token order (handles 'LAST, FIRST')."""
    text = unicodedata.normalize("NFKD", name.translate(_TRANSLITERATION))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = re.sub(r"[^A-Za-z0-9\s]", " ", text)
    tokens = sorted(t.upper() for t in text.split() if t)
    return " ".join(tokens)


@dataclass(frozen=True)
class NameComparison:
    """Deterministic explanation of a cross-document name comparison."""

    matched: bool
    exact_raw_match: bool
    normalized_match: bool
    similarity: float
    classification: str  # exact | formatting_only | fuzzy_match | mismatch | missing
    threshold: float
    normalized_a: str
    normalized_b: str


def compare_names(name_a: str | None, name_b: str | None, *, threshold: float = 0.85) -> NameComparison:
    """Compare names, distinguishing formatting/token-order from genuine differences.

    ``exact``: identical raw strings; ``formatting_only``: equal after accent,
    punctuation, case, and token-order normalization; ``fuzzy_match``: minor
    typo/transliteration above the configured similarity threshold; ``mismatch``:
    below threshold or missing a name.
    """
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("name match threshold must be between 0.0 and 1.0")
    if not name_a or not name_b:
        return NameComparison(False, False, False, 0.0, "missing", threshold, "", "")
    normalized_a = normalize_name(name_a)
    normalized_b = normalize_name(name_b)
    if normalized_a and normalized_a == normalized_b:
        exact_raw = name_a == name_b
        return NameComparison(
            True, exact_raw, True, 1.0, "exact" if exact_raw else "formatting_only",
            threshold, normalized_a, normalized_b,
        )
    similarity = round(SequenceMatcher(None, normalized_a, normalized_b).ratio(), 4)
    matched = bool(normalized_a and normalized_b and similarity >= threshold)
    return NameComparison(
        matched, False, False, similarity, "fuzzy_match" if matched else "mismatch",
        threshold, normalized_a, normalized_b,
    )


def has_non_latin_letters(name: str) -> bool:
    """Keep script-mixing/lookalike names visible instead of normalizing them away."""
    for character in name:
        if character.isalpha():
            decomposed = unicodedata.normalize("NFKD", character)
            base_letters = [ch for ch in decomposed if ch.isalpha()]
            if base_letters and any(not ("A" <= ch.upper() <= "Z") for ch in base_letters):
                return True
    return False


def normalize_text_for_grounding(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    return re.sub(r"\s+", " ", text).strip().upper()


def compute_age_years(dob: date, ref_date: date) -> int:
    years = ref_date.year - dob.year
    if (ref_date.month, ref_date.day) < (dob.month, dob.day):
        years -= 1
    return years


def compute_effective_ownership(chain_pcts: list[Decimal]) -> Decimal:
    """Multiply ownership percentages along a chain (e.g., [60, 70] -> 42.00%)."""
    eff = Decimal("1")
    for pct in chain_pcts:
        eff *= pct / Decimal("100")
    return (eff * Decimal("100")).quantize(Decimal("0.01"))
