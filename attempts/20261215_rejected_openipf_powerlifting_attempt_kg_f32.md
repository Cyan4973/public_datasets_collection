# openipf_powerlifting_attempt_kg_f32

- Date: 2026-12-15
- Status: rejected
- Candidate dataset: OpenIPF (OpenPowerlifting, IPF-affiliated federations) declared attempt weights in kg, signed (negative = failed attempt), one float32 series per lift: bench (`Bench1-3Kg`) and deadlift (`Deadlift1-3Kg`). Squat was dropped earlier as a Strict v2 sibling clone of deadlift. One sample is one federation's attempts in CSV file order.
- Source: https://openpowerlifting.gitlab.io/opl-csv/files/openipf-latest.zip, snapshot `openipf-2026-12-12-01868f5d` (zip 69,050,496 B, sha256 855fcb57…, CSV 333,905,463 B, 1,549,150 rows). Public domain: the bundled `LICENSE.txt` says "all CSV data is waived of all copyright and related or neighboring rights", and opl-csv `print.html` says "All competition data ... contributed to the Public Domain".
- Why it looked promising: there is no powerlifting or strength-sport material anywhere in the local or downstream corpus. The source is one public-domain bulk CSV with 182 federation samples (4,866,621 values, 19,466,484 B, median 8,511.5 values per sample). Strict v2 rated it OK: nearest neighbour nd:cms Jet_btagCMVA at fdist 0.34/0.38, bench gap_pct -5.33.
- Failure class: width_honesty / widened_lower_precision_values (secondary: homogeneity / mixed tick lattice)
- What happened:
  - The recipe is mechanically sound. `gate.py` passes with no warnings. `verify.sh` passes: its independent DictReader + Decimal path byte-matches all 182 samples. `build.sh` is local-only, and names and text columns are dropped.
  - Inspecting the stored bytes showed the float32 values are a widened half-precision code:
    - bench: 2,796,690 of 2,808,715 values (99.572%) round-trip exactly through IEEE binary16;
    - deadlift: 2,048,503 of 2,057,906 values (99.543%) do;
    - in exactly those values the low 13 mantissa bits are zero;
    - 179 of 182 samples have an f16-recoverable fraction above 0.90 (the guard set by the `google_clusterdata2011_task_usage_f32` precedent, where a CPU-rate series was excluded as "a widened half-precision code"), and the median sample is 1.0.
  - The manifest justifies float32 with "binary16/bfloat16 cannot (0.01 kg steps above 64 kg)". That holds only for the ~0.44% of values from meets recorded in pounds (lb) and converted to kg:
    - classifying each meet (Federation, Date, MeetName) by the share of its attempt cells on the 0.5 kg grid gives a cleanly bimodal split: 177 meets below 0.30 (USAPL 113, USPF 36, Fedepotencia 11, NPAJ 8, BPA 4, AMP 3, NAPF 1, IPF 1), 17,174 meets at 0.90 or above, and none in [0.30, 0.50);
    - in the kg-recorded meets, 99.991% of attempt values are binary16-exact (bench 2,802,532 of 2,802,786; deadlift 2,058,407 of 2,058,593);
    - all 440 exceptions are off the 0.25 kg grid, i.e. stray lb conversions (102.06 = 225 lb, 272.16 = 600 lb).
  - The lb regime also breaks the recipe's own homogeneity claim (one 2.5 kg kg-plate lattice). The entire Fedepotencia sample in each series is lb-converted: 0.06% of bench and 0.16% of deadlift values sit on the 2.5 kg lattice, and the top values are 102.06, 61.23 and 83.91 kg (225, 135 and 185 lb).
  - So the 32-bit width can only be defended by keeping a contaminating regime. Any homogeneous version of this material is a binary16 family. As with `noaa_gdp_hourly_drifter_trajectory_latlon_f64` (rejected because its float64 positions were float32-exact apart from one anomalous drifter), this is a width mirror and cannot be repaired within a 32-bit recipe.
- Evidence:
  - Judge scratch scripts are in /tmp/autocollect/openipf_powerlifting_attempt_kg_f32/ (inspect.py, homog.py, src.py, meets.py, bimodal.py, width.py, f16frac.py, bw.py).
  - Per-sample f16-recoverable fraction:
    - bench: min 0.06846 (Fedepotencia), then 0.69461 (NPAJ), 0.97943 (USAPL), 0.98724 (USPF); median 1.0;
    - deadlift: min 0.04386 (Fedepotencia), then 0.98188 (USAPL); median 1.0.
  - Per-meet distribution of the 0.5 kg-grid share (decile: meets, emitted values):
    - [0.0, 0.1): 90 meets, 10,495 values
    - [0.1, 0.2): 54 meets, 9,206 values
    - [0.2, 0.3): 33 meets, 5,771 values
    - [0.5, 1.0): 6 meets outside the top decile, 551 values
    - [0.9, 1.0]: 17,174 meets, 4,860,828 values
  - BodyweightKg probe: 1,533,851 values, only 31.8% binary16-recoverable, 424,315 two-decimal values.
- Logs: .data/logs/openipf_powerlifting_attempt_kg_f32/download.latest.log, build.latest.log, verify.latest.log (verify re-run by the judge on 2026-12-15: "verify ok").
- Decision: Reject as a 32-bit family. The parser and validation in staging/openipf_powerlifting_attempt_kg_f32/scripts/openipf.py are reusable: strict header and value regex, license check, snapshot.json pinning, independent verify path.
- Retry conditions: Re-propose as a 16-bit candidate (e.g. `openipf_powerlifting_attempt_kg_f16`, IEEE binary16, `float_format = "ieee754"` in manifest and index). It must:
  1. exclude lb-recorded meets: meets where fewer than 50% of all non-empty Squat/Bench/Deadlift 1-3 cells are multiples of 0.5 kg (177 meets in this snapshot; Fedepotencia leaves entirely);
  2. drop any remaining lifter-lift entry with a cell that is not a multiple of 0.25 kg (about 440 values), document the counts, and assert an exact binary16 round-trip for every emitted value in build and verify;
  3. re-run the squat/deadlift sibling check at 16 bits;
  4. pass 16-bit novelty and Strict v2.

  Revisit OpenIPF at 32 bits only for a genuinely float32 column such as BodyweightKg, and only after showing that its weight-class-limit placeholder values (82.5, 75 and 90 dominate) are one homogeneous regime with the measured weigh-ins.

## Judge checks

- `python3 tools/autocollect/gate.py staging/openipf_powerlifting_attempt_kg_f32`: PASS, no warnings.
- `bash staging/openipf_powerlifting_attempt_kg_f32/verify.sh`: verify ok (bench 94 samples / 11,234,860 B, deadlift 88 / 8,231,624 B).
- Bytes: decoded samples at five quantiles per series with `struct '<f'`. The ranges (bench -455..455, deadlift -550..410), sign shares and plate-lattice modes are consistent with real attempts. I then computed the per-sample binary16 round-trip and low-13-bit-zero shares over all 182 stored samples.
- Source: streamed the pinned CSV. Rows are grouped by meet (437 of 28,449 meets split). Small values are genuine youth and bench-only attempts plus a few ±1 source glitches.
- Rights: read the zip's `LICENSE.txt` and fetched opl-csv `print.html`; both carry the public-domain waiver. No dated snapshot archive exists, only the weekly latest files.
- Novelty: `novelty.py --url … --terms powerlifting openpowerlifting openipf weightlifting barbell` found matches only in this candidate's own staging and ledger rows. `--type/--instrument/--archive` found 0 matches. Vocabulary neighbour: sports_game_records (chess.com 16-bit, StatsBomb 32-bit).
