# OpenIPF (OpenPowerlifting, IPF-Affiliated Federations; Public Domain): Declared Bench-Press and Deadlift Attempt Weights in kg (Bench1-3Kg, Deadlift1-3Kg; negative = failed attempt), kg-Recorded Meets Only, Exact IEEE Binary16 (float_format = ieee754), One Federation per Sample in CSV File Order

- Candidate id: `openipf_powerlifting_attempt_kg_f16`
- Width: float16
- Quantity: Signed declared attempt load in kilograms (negative = missed attempt) on the 0.25/0.5/2.5 kg plate lattice. One series per lift (bench, deadlift); squat is to be re-checked as a sibling of deadlift at 16 bits.
- Source: https://openpowerlifting.gitlab.io/opl-csv/
- Resources: https://openpowerlifting.gitlab.io/opl-csv/files/openipf-latest.zip, https://openpowerlifting.gitlab.io/opl-csv/print.html
- License: Public domain (waiver of all copyright and related rights)
- License evidence: https://openpowerlifting.gitlab.io/opl-csv/print.html
- License quote: Bundled LICENSE.txt: 'all CSV data is waived of all copyright and related or neighboring rights'. opl-csv print.html: 'All competition data ... contributed to the Public Domain' (quoted and verified in attempts/20261215_rejected_openipf_powerlifting_attempt_kg_f32.md).
- Natural record: One federation's attempts in CSV file order. Rows are grouped by meet within each federation, and the OpenPowerlifting opl-data repository is organized as meet-data/<federation>/. This is the same sample unit the 32-bit build used, and the judge did not flag it.
- Estimated samples: 180
- Estimated primary values: 4,860,000
- Estimated download bytes: 69,100,000
- Estimated primary bytes: 9,720,000
- Decode path: Unzip with zipfile, then csv.DictReader with a strict header and value regex (the reusable openipf.py logic described in the rejection report). Classify meets by (Federation, Date, MeetName) on the share of non-empty Squat/Bench/Deadlift 1-3 cells that are multiples of 0.5 kg; keep meets at >= 50%. Drop lifter-lift entries with any cell off the 0.25 kg grid. Encode each value with struct.pack('<e') and assert that the exact binary16 round-trip equals the Decimal source value.
- Novelty kind: new_modality
- Measurement type: strength_sport_attempt_load
- Instrument line: openpowerlifting_meet_results
- Archive collection: openpowerlifting_opl_csv
- Novelty evidence: Explicit registry retry_condition for openipf_powerlifting_attempt_kg_f32 (rejected 2026-12-15 as a widened half-precision code): 'Re-propose as a 16-bit candidate (e.g. openipf_powerlifting_attempt_kg_f16, IEEE binary16, float_format = "ieee754" ...)'. The rejection report states that no powerlifting or strength-sport material exists in the local or downstream corpus; novelty.py --type/--archive returned 0. The 32-bit Strict v2 result was OK (nearest fdist 0.34/0.38). No 16-bit build exists yet, and the id is absent from datasets, staging, status and ledger.
- Homogeneity: kg-recorded meets only (bimodal split per the judge: 17,174 meets >= 0.90 on-grid versus 177 below 0.30, none in [0.30, 0.50)). The ~440 stray lb conversions are dropped. One unit (kg) and one plate lattice. Bench and deadlift are separate series. Squat was a Strict v2 sibling clone of deadlift at 32 bits and must be re-checked at 16.
- Risks: (1) Rule-8 exposure: the natural record could be judged to be one meet (about 170 values on average). A federation groups many meets, although that grouping is the source's own directory structure and was not flagged before. (2) Only a weekly 'latest' zip exists, with no dated archive, so the build must pin the sha256 and fail cleanly on drift. (3) Strict v2 at 16 bits is untested. Low-cardinality f16 values should be distinct from chess.com u16 ratings, but this is unproven. (4) The scout's liveness probe pulled the full 69 MB zip because the host ignores Range requests (HTTP 200, not 206).
- Probe evidence: HEAD: HTTP/2 200, content-length 69,098,610, last-modified Sat, 19 Dec 2026 03:05:34 GMT. Range requests are not honoured (a 1-byte range returned 200 with the full body, discarded to /dev/null). The prior judge report documents the full CSV statistics: 1,549,150 rows; bench 2,802,532 of 2,802,786 and deadlift 2,058,407 of 2,058,593 values binary16-exact in kg meets.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_16bit/scout.20261222_134625_045775.jsonl`).
