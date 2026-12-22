# OpenIPF powerlifting declared attempt loads, IEEE binary16: development

## Outcome

`openipf_powerlifting_attempt_kg_f16` is accepted, built from the pinned OpenIPF weekly bulk export `openipf-2026-12-19-ff7206c5`.

This is the 16-bit retry of `openipf_powerlifting_attempt_kg_f32`, rejected on 2026-12-15 as a widened half-precision code. Each of the four registry retry conditions is met:
1. lb-recorded meets are excluded;
2. off-0.25-kg entries are dropped, and an exact binary16 round-trip is asserted in build and verify;
3. the squat sibling check was re-run at 16 bits;
4. novelty and Strict v2 pass at 16 bits.

No powerlifting or strength-sport material exists in the local or downstream corpus. Strict v2 rates both series STRONG.

## Source and rights

- Source: `https://openpowerlifting.gitlab.io/opl-csv/files/openipf-latest.zip`. OpenIPF is the IPF-affiliated-federation subset of OpenPowerlifting.
- Snapshot: `openipf-2026-12-19-ff7206c5`.
  - Zip: 69,098,610 B, SHA-256 `2a989e53d5cf5a803526972216288b9e21c99d6d089b43c88e7dfc2a835f42c4`.
  - CSV member: 334,619,081 B, CRC-32 `0dd300d9`, 1,553,619 rows, Last-Modified Sat, 19 Dec 2026 03:05:34 GMT.
- License: public-domain waiver.
  - The bundled `LICENSE.txt` says: "To the extent possible under law, all CSV data is waived of all copyright and related or neighboring rights."
  - opl-csv `print.html` says: "All competition data available on this website are contributed to the Public Domain ... waived of all copyright and related or neighboring rights."
  - `download.sh` checks both texts.
- Privacy: names and demographics are never written. Only numeric loads are emitted; the index carries federation names only.
- Pinning: the host publishes only a rolling weekly file (no dated archive) and ignores Range requests. `download.sh` therefore pins snapshot name, zip size, CSV size and CRC, writes `snapshot.json` (with the zip SHA-256), and fails with a clear drift message unless `OPENIPF_ALLOW_DRIFT=1`. A rebuild after the next weekly replacement needs a re-pin.

## Shape and conversion

- **Sample unit.** One sample is one federation's 1st-3rd attempt cells for one lift, in CSV row order (attempts 1, 2, 3 within a row). Federation is the source's own partition (`meet-data/<federation>/`, `Federation` column).
- **Meet classification.** Meets are keyed on (Federation, Date, MeetName) and kept as kg-recorded when at least 50% of their non-empty Squat/Bench/Deadlift 1-3 cells are multiples of 0.5 kg.
  - 17,251 kept, 175 dropped.
  - Dropped by federation: USAPL 112, USPF 35, Fedepotencia 11 (all of it), NPAJ 8, BPA 4, AMP 3, NAPF 1, IPF 1.
  - The split is bimodal: every dropped meet scores below 0.30, and no meet falls in [0.30, 0.50). Seven kept meets (852 cells) fall in [0.50, 0.90).
- **Per-entry grid.** A lifter-lift entry with any cell off the 0.25 kg grid is dropped whole:
  - bench: 174 entries, 240 off-grid cells, 506 values;
  - deadlift: 113 entries, 166 cells, 312 values.
- **Conversion.** `Decimal(text)` to `struct.pack('<e')`, with `Decimal(unpack(pack(v))) == Decimal(text)` asserted for every value. Verify repeats the check through an integer-hundredths path.
- **Missing values.** Empty cells are skipped and never zero-filled; there are no zero cells.
- **Excluded columns.** 4th attempts, Best3 columns and text columns.
- **Squat.** Not emitted. At 16 bits it was a near-clone of deadlift: fdist 0.062, d_bf 0.016, c_top3 0.016. It escaped the clone verdict only on the 3.0 pp production-gap rule (3.76 pp).
- **Small federations.** Federations with fewer than 1,000 values are not emitted: 17 for bench (8,267 values) and 22 for deadlift (11,351 values).

## Accepted output

| Series | Samples | Values | Bytes | Median values/sample | Min / max sample | Range (kg) | Missed share | Distinct |
|---|---:|---:|---:|---:|---|---|---:|---:|
| `openipf_bench_attempt_kg_f16` | 92 | 2,806,837 | 5,613,674 | 9,282.5 | 1,000 / 447,731 | [-575, 455] | 28.99% | 1,406 |
| `openipf_deadlift_attempt_kg_f16` | 87 | 2,056,274 | 4,112,548 | 8,390 | 1,003 / 415,075 | [-587.5, 420] | 19.87% | 1,398 |
| **Total** | **179** | **4,863,111** | **9,726,222** | 8,969 | | | | |

- Lattice: bench 98.75% multiples of 2.5 kg and 1.25% of 0.5 kg; deadlift 98.91% and 1.09%. Nine values sit on the 0.25 kg grid only.
- Strict v2: STRONG.
  - Bench: nearest `us4us_ring_usct_forearm_rf_i16`, fdist 0.7955; gap_pct -8.06%; top op `zl.tokenize_numeric_sorted`.
  - Deadlift: nearest `tr_train:har_body_gyro`, fdist 0.5781; gap_pct -3.78%; top op `zl.range_pack`.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate.** `python3 tools/autocollect/gate.py staging/openipf_powerlifting_attempt_kg_f16`: PASS, no warnings.
- **Verify.** `bash staging/openipf_powerlifting_attempt_kg_f16/verify.sh`, re-run by the judge on 2026-12-22: verify ok, 4,882,729 binary16 round-trips asserted. Every sample byte-matches the independent derivation. `build.sh` uses only the local zip and `snapshot.json`.
- **Bytes.** All 179 samples were decoded with `struct` (scripts in `/tmp/autocollect/openipf_powerlifting_attempt_kg_f16/`: `inspect.py`, `lattice.py`).
  - Read as `<H`, the half exponent fields are 15-24 and match IEEE binary16 for 1-590 kg. Read as bfloat16, the same patterns would give 1e10-1e15, so the bfloat16 reading is ruled out.
  - No NaN, infinity or subnormal values, and no duplicate sample hashes.
  - Per-federation off-2.5 share is at most 5.66%, so no federation uses a different tick.
- **Source.** `src.py` streams the pinned CSV.
  - It confirms the 7 ambiguous kept meets (6 tiny, plus USPF YMCA Nationals 1985 with 759 cells, whose off-grid entries are already dropped).
  - It traces the outliers to source quirks, together under 0.002% of values: CBLB deadlifts at 2.5 kg ×25, USAPL deadlifts at -1 ×20, and fewer than 20 bench/deadlift values beyond 450 kg.
  - About 4% of values repeat because one lifter is entered in several divisions; the source records it that way.
  - Bench events: SBD 2.01M and bench-only 0.78M values. Equipment: Raw 1.95M and Single-ply 0.86M. All are the same declared-load quantity.
- **Rights.** The judge read the zip `LICENSE.txt` and the downloaded `print.html` directly. No credentials appear in any script.
- **Novelty.**
  - `novelty.py --terms powerlifting openpowerlifting openipf barbell deadlift weightlifting` matches only this recipe and the rejected f32 row.
  - `--type strength_sport_attempt_load --instrument openpowerlifting_meet_results --archive openpowerlifting_opl_csv` returns 0.
  - The `--url` mode crashes on a malformed URL in an unrelated recipe, so the judge grepped manifests for the host by hand: no other user.
  - Label: `new_source`, a new source and quantity within the existing sports-records vocabulary, not a new modality.
- **Sample unit.** Federation grouping of one bulk table follows accepted entity-key table partitions (`bts_ontime_airport_month_taxi_out_minutes_u8`, `dvsa_mot_test_odometer_mileage_u32`) and the unit the f32 judge accepted. Per-meet records (about 160 values) would be sub-floor fragments.
