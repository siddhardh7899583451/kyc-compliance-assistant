# KYC Assistant OCR Evaluation

- Generated: 2026-12-27T05:11:28.704195+00:00
- Git commit: `c6b3757`
- Engine: tesseract 5.4.0.20240606 (binary: `C:\Program Files\Tesseract-OCR\tesseract.exe`)
- Scope: separate Tesseract benchmark; NOT blended with the offline scripted gate.

## Clean image-only renders (OCR upper bound)

- Cases sampled: 12 clean controls; documents: 52

| Metric | Measured |
|---|---:|
| Character error rate (normalized Levenshtein) | 4.88% |
| Field extraction accuracy (exact normalized) | 65.9% (116/176) |
| Routing accuracy | 100.0% |
| Mean OCR confidence | 87.8 |
| `has_text_layer` stayed false | True |

## Degraded blurred/rotated specimen(s)

- Documents measured: 1

| Metric | Measured |
|---|---:|
| Character error rate | 68.22% |
| Field extraction accuracy | 0.0% (0/6) |
| Routing accuracy | 0.0% |
| Mean OCR confidence | 30.7 |

## Pipeline guard (image-only documents never auto-clear)

- Benchmark image-only documents: 1; route: `REVIEW_QUEUE`; auto-cleared: 0; grounding modes observed: []
- Clean case `clean-ind-001` re-rendered as 4 image-only pages: OCR applied on all=True, route: `REVIEW_QUEUE`, auto-cleared: False, grounding modes=['ocr_fuzzy'] (11 grounded fields)

### Clean-render field misses
- clean-ind-001/clean-ind-001-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'XA42587D<0GBR9005145F3104127<<<<<<<<<<<<<<00', got None
- clean-ind-001/clean-ind-001-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-001/clean-ind-001-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-002/clean-ind-002-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'XBCFD7A4<9GBR9005145F3104127<<<<<<<<<<<<<<02', got None
- clean-ind-002/clean-ind-002-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-002/clean-ind-002-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-003/clean-ind-003-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRTAYLOR<<ROBIN<<<<<<<<<<<<<<<<<<<<<<<<<<', got 'P<GBRTAYLOR<<ROBING<<<<<eeedededdddddddddddd', mrz2: expected 'X422D9B1<7GBR9005145F3104127<<<<<<<<<<<<<<06', got None
- clean-ind-003/clean-ind-003-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-003/clean-ind-003-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-004/clean-ind-004-2.pdf: date_of_birth: expected '1990-05-14', got None, passport_number: expected 'X5ABDFDA', got 'XS5SABDFDA', mrz1: expected 'P<GBRMORGAN<<ALEX<<<<<<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'X5ABDFDA<8GBR9005145F3104127<<<<<<<<<<<<<<04', got 'XSABDFDA<S8GBR9IOO051L45F3104127<<<<<<<ccecee<<04'
- clean-ind-004/clean-ind-004-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-004/clean-ind-004-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-005/clean-ind-005-2.pdf: mrz1: expected 'P<GBRMORGAN<<ALEX<<<<<<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'X044F66F<1GBR9005145F3104127<<<<<<<<<<<<<<08', got None
- clean-ind-005/clean-ind-005-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-005/clean-ind-005-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-006/clean-ind-006-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMORGAN<<ALEX<<<<<<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'XD4255FC<9GBR9005145F3104127<<<<<<<<<<<<<<02', got 'XD4255FC<9GBRIODOSL4ASFSLO4ALZAT<cceddddddee<<02'
- clean-ind-006/clean-ind-006-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-006/clean-ind-006-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-007/clean-ind-007-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'XFB7115F<0GBR9005145F3104127<<<<<<<<<<<<<<00', got 'XFBVLLSF<OGBRIOOSL45F3104127<<<ceeeddee<<<00'
- clean-ind-007/clean-ind-007-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-007/clean-ind-007-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-008/clean-ind-008-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'X0966504<7GBR9005145F3104127<<<<<<<<<<<<<<06', got None
- clean-ind-008/clean-ind-008-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-008/clean-ind-008-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-009/clean-ind-009-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRJORDAN<<CASEY<<<<<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'X2A889DB<0GBR9005145F3104127<<<<<<<<<<<<<<00', got None
- clean-ind-009/clean-ind-009-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-009/clean-ind-009-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-ind-010/clean-ind-010-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'X6AC58AE<8GBR9005145F3104127<<<<<<<<<<<<<<04', got None
- clean-ind-010/clean-ind-010-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-ind-010/clean-ind-010-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-corp-001/clean-corp-001-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'XE48E7C9<3GBR9005145F3104127<<<<<<<<<<<<<<04', got 'XEASETCI<3SGBRIOOSL4ASFSLO4ALZT<ccedddddcee<O4'
- clean-corp-001/clean-corp-001-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-corp-001/clean-corp-001-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
- clean-corp-002/clean-corp-002-2.pdf: date_of_birth: expected '1990-05-14', got None, mrz1: expected 'P<GBRMUSTERMANN<<ERIKA<<<<<<<<<<<<<<<<<<<<<<', got None, mrz2: expected 'X6F76DFF<4GBR9005145F3104127<<<<<<<<<<<<<<02', got 'X6F76DFF<4GBR9OQ051L45F3104127<<<<<eededee<<02'
- clean-corp-002/clean-corp-002-3.pdf: address: expected '12 Example Road, London SW1A 1AA', got '12 Example Read, London SW1A 1AA'
- clean-corp-002/clean-corp-002-4.pdf: iban: expected 'GB82WEST12345698765432', got 'GBS2WEST12345698765432'
