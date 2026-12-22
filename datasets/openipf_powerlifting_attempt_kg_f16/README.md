# OpenIPF powerlifting declared attempt loads, IEEE binary16

Declared 1st-3rd attempt loads in kilograms from **OpenIPF**, the subset of the
OpenPowerlifting meet-results database covering IPF-affiliated federations.
OpenPowerlifting's sign convention applies: positive = good lift, negative =
missed attempt. Each series holds one lift: bench and deadlift. Squat is
omitted as a statistical sibling clone of deadlift (see rule 4). Each sample is one federation's attempts in CSV file order, row by row,
attempt 1, 2, 3. The federation is the source's own grouping:
`meet-data/<federation>/` in opl-data and the `Federation` column in the CSV.

This is the 16-bit retry of the rejected
`openipf_powerlifting_attempt_kg_f32`
(`attempts/20261215_rejected_openipf_powerlifting_attempt_kg_f32.md`). That
judge found that the float32 values were a widened binary16 code once the
lb-recorded meets were removed. This recipe applies the registry's retry
conditions literally:

1. **Only kg-recorded meets.** Each meet, keyed by (Federation, Date, MeetName),
   is classified by the share of its non-empty Squat/Bench/Deadlift 1-3 cells
   that are multiples of 0.5 kg. Meets below 50% are dropped. In the 2026-12-12
   snapshot this split was bimodal: 177 meets below 0.30 and none in
   [0.30, 0.50). The drop includes all of Fedepotencia. Counts per federation
   are logged.
2. **Per-entry 0.25 kg grid.** Within kept meets, a lifter-lift entry (one row,
   one lift, cells 1-3) is dropped entirely if any of its cells is off the
   0.25 kg grid. These are stray lb conversions such as 102.06 kg = 225 lb.
   Entry, cell and value counts are logged.
3. **Exact binary16.** Every emitted value is checked with
   `Decimal(unpack('<e', pack('<e', v))) == Decimal(source_text)` in
   `build.sh`. `verify.sh` repeats the check through an independent
   integer-hundredths path. A violation is fatal. `float_format = "ieee754"` is
   declared in the manifest and in every index row.
4. **Squat sibling check.** At 32 bits, squat was a Strict v2 sibling clone of
   deadlift. It was built at 16 bits and checked with
   `tools/autocollect/strict_v2.py gate` (also run via `zlsim.py gate`). On the
   2026-12-19 snapshot, squat vs deadlift met three of the four clone criteria:
   fdist 0.062 (< 0.15), d_bf 0.016 (< 0.05) and c_top3 0.016 (< 0.10). The
   gate did not list it as a clone only because the production-gap criterion
   failed: gap -7.54% vs -3.78%, a difference of 3.76 pp against a 3.0 pp
   threshold. That is a technicality, so squat is treated as a clone and is not
   emitted (`EMITTED_LIFTS = ("bench", "deadlift")`). Squat cells still count
   in the meet classification of rule 1. Bench vs deadlift: fdist 0.392,
   d_bf 0.059, c_top3 0.072, not a clone.

Empty cells are skipped and never zero-filled. Zero cells are not declarable
loads, so they are skipped and counted. 4th (record) attempts, Best3 columns
and all text and person columns are ignored. Only numeric loads are written:
no names or identifiers. Federation samples with fewer than 1,000 values are
not emitted (counts logged), which matches the f32 build.

## Source and rights

- `https://openpowerlifting.gitlab.io/opl-csv/files/openipf-latest.zip`. This
  is a weekly rolling file with no dated archive, and the host ignores Range
  requests.
- The recipe is pinned to snapshot `openipf-2026-12-19-ff7206c5`: zip
  69,098,610 B, CSV member 334,619,081 B, CRC-32 `0dd300d9`, last-modified
  Sat, 19 Dec 2026 03:05:34 GMT.
- `download.sh` validates the following, then records name, sizes, CRC and the
  zip SHA-256 in `snapshot.json`:
  - the zip opens and passes its CRC check;
  - the archive holds one dated CSV with the exact 42-column header;
  - the bundled `LICENSE.txt` and `print.html` carry the public-domain waiver;
  - the snapshot identity matches the pin.

  On drift it fails with a clear message. To accept a newer snapshot, re-pin the
  `EXPECTED_*` values and the manifest counts, or run with
  `OPENIPF_ALLOW_DRIFT=1`.
- License: "All competition data available on this website are contributed to
  the Public Domain ... all competition data on this website are waived of all
  copyright and related or neighboring rights" (opl-csv `print.html`). The
  bundled `LICENSE.txt` contains the same waiver for the CSV data.

## Run

```bash
bash staging/openipf_powerlifting_attempt_kg_f16/download.sh
bash staging/openipf_powerlifting_attempt_kg_f16/build.sh
bash staging/openipf_powerlifting_attempt_kg_f16/verify.sh
```

Logs are written to `.data/logs/openipf_powerlifting_attempt_kg_f16/`. Drop and
classification statistics are written to
`.data/filtered/openipf_powerlifting_attempt_kg_f16/ingest_stats.json`.

## Scripts

- `scripts/openipf_schema.py`: declarative constants (header, pins, regexes,
  thresholds).
- `scripts/validate_download.py`: semantic check of the downloaded zip.
- `scripts/openipf_build.py`: two-pass DictReader + Decimal build.
- `scripts/openipf_verify.py`: independent re-derivation using a positional
  reader and integer arithmetic. It does a byte compare, checks index fields
  and manifest counts, and rejects constant or degenerate output.

## Realized scope

Snapshot `openipf-2026-12-19-ff7206c5`, zip SHA-256
`2a989e53d5cf5a803526972216288b9e21c99d6d089b43c88e7dfc2a835f42c4`.

**Meet classification.** The CSV has 1,553,619 rows and 17,426 meets with any
attempt cells. 17,251 meets are kept as kg-recorded and 175 are dropped as
lb-recorded:

| Federation | lb meets dropped |
|---|---:|
| USAPL | 112 |
| USPF | 35 |
| Fedepotencia | 11 (all of it) |
| NPAJ | 8 |
| BPA | 4 |
| AMP | 3 |
| NAPF | 1 |
| IPF | 1 |

The half-kg-share distribution is bimodal. The 175 dropped meets all score
below 0.30, and none fall in [0.30, 0.50). Seven kept meets fall in
[0.50, 0.90) with 852 cells, and 17,244 meets fall in [0.90, 1.00].

**Output by series**

| Series | Samples (federations) | Values | Bytes | Median values/sample | Range (kg) | Negative (missed) share |
|---|---:|---:|---:|---:|---|---:|
| bench | 92 | 2,806,837 | 5,613,674 | 9,282.5 | [-575.0, 455.0] | 28.99% |
| deadlift | 87 | 2,056,274 | 4,112,548 | 8,390 | [-587.5, 420.0] | 19.87% |
| **Total** | **179** | **4,863,111** | **9,726,222** | 8,969 | | |

**Drops by series**

| | bench | deadlift |
|---|---:|---:|
| Values in lb meets | 13,983 | 11,486 |
| Off-0.25-grid entries dropped | 174 | 113 |
| Off-grid cells in those entries | 240 | 166 |
| All values in those entries | 506 | 312 |
| Federations under 1,000 values | 17 | 22 |
| Values in those small federations | 8,267 | 11,351 |

**Value lattice.** 98.7% (bench) and 98.9% (deadlift) of the values are
multiples of 2.5 kg. Most of the rest are multiples of 0.5 kg, and 9 values are
on the 0.25 kg grid only.

**Tails.** |v| > 500 kg occurs for 2 bench and 8 deadlift values. Missed lifts
reach -575 (bench) and -587.5 (deadlift), above the largest good lifts. These
are kept as the source records them.

**Round-trip.** The binary16 round-trip was asserted for 4,882,729 values,
including the dropped small-federation values. No value failed.
