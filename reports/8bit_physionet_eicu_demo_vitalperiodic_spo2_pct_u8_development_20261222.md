# eICU-CRD Demo bedside-monitor SpO2 uint8 development

## Outcome

Accepted `physionet_eicu_demo_vitalperiodic_spo2_pct_u8` from the open-access
PhysioNet eICU Collaborative Research Database Demo 2.0.1.

The family is peripheral oxygen saturation (SpO2, integer percent) from pulse
oximeters interfaced to ICU bedside monitors. The Philips eICU system stores it
in `vitalPeriodic.sao2` as the median of monitor values over each 5-minute
interval. One sample is one ICU unit stay, time-ordered.

The local corpus has no SpO2 or oxygen-saturation family at any width, and the
downstream corpus has none either. Neighbouring clinical vital-sign trend
families do exist: VitalDB EtCO2 u8, Fitbit heart rate u8 and BUT CGM glucose
u8. Novelty is therefore recorded as `new_quantity`, not a new modality.

## Source and rights

- Source: PhysioNet `eicu-crd-demo` 2.0.1, `vitalPeriodic.csv.gz`. It is the
  latest version (2.0 in 2019, 2.0.1 in 2021).
- Compressed bytes: 19,391,070
- SHA-256: `04dc093a2e77cd4c52ac7f2a47a8356fbb7456c7f15deb20d5abb1ca4303231d`.
  It is cross-checked against the upstream `SHA256SUMS.txt` (2,805 B, sha256
  `eadde92e...0e21`).
- `LICENSE.txt`: 25,815 B, sha256 `bcdfcd4f...2017`. It is the full ODbL 1.0
  text and is pinned.
- License: Open Data Commons Open Database License v1.0 (ODbL-1.0).

The project page shows "Open Access", Access Policy "Anyone can access the
files, as long as they conform to the terms of the specified license.", and
License "Open Data Commons Open Database License v1.0". All tables are
de-identified to the HIPAA Safe Harbor provision; patients are known only by a
numeric `patientunitstayid`. ODbL attribution and share-alike obligations are
recorded in the README and manifest. ODbL PhysioNet precedent:
`physionet_cogwear_galaxy_watch4_ppg_green_raw_u32`.

## Shape and conversion

- **Parsing:** the gzip CSV (19 columns, exact header required) is parsed with
  `csv.DictReader`, addressing columns by name. Only `sao2` is used;
  `observationoffset` is used only as the sort key.
- **Token rules:** each non-blank token must be a plain decimal integer in
  0..100 and is stored unchanged as one byte. The full table has no invalid
  tokens.
- **Missing values:** 193,260 blank tokens are dropped and counted. Gaps
  shorten the stream; nothing is imputed.
- **Duplicates:** the single duplicate `(stay, offset)` among non-blank rows
  has equal values. The row with the smallest `vitalperiodicid` is kept.
- **Zeros:** 1,555 stored zeros in the table, 246 in the kept stays (0.03%),
  are kept as published. They are likely probe-off artifacts.
- **Threshold:** stays with fewer than 1,000 kept values (about 3.5 days) are
  excluded and counted: 1,965 stays holding 660,234 values.
- **Representation:** `native_numeric`, one primary series `sao2_pct_u8`. No
  other vitals or tables are emitted.

## Accepted output

| Measure | Value |
| --- | --- |
| Table rows | 1,634,960 |
| Unit stays | 2,375 |
| Stays with any sao2 | 2,330 |
| Non-blank sao2 values | 1,441,700 |
| Primary samples (stays with ≥1,000 values) | 365 |
| Primary values and bytes | 781,465 |
| Minimum sample | 1,003 values |
| Median sample | 1,567 values |
| Maximum sample | 12,990 values |

Aggregate decoded SHA-256 (samples concatenated in index order):
`1f2502054f5e9291bc5074127b1fb1ff9b84d0e720c0a382fe36810fcb1aae83`

Strict v2 verdict is OK:

- best_bf 3.31, top operation `zl.delta_int`
- gap_pct -1.93
- nearest family `local:hf_simulamet_jammertest25_gsv_cn0_u8` at fdist 0.214,
  d_bf 0.152, c_top3 0.162
- no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate and verify:** I re-ran `gate.py` (PASS, no warnings) and `verify.sh`
  (selftest plus byte comparison of all 365 stays against the second parser,
  which splits lines itself: OK).
- **Offline build:** a grep of `build.sh`, `verify.sh` and the script finds no
  network calls or credentials.
- **Byte distribution:** I read all samples with stdlib Python. 100 is 21.49%,
  98 is 13.45%, 97 is 12.68%, 99 is 12.56%, 96 is 11.06%, and 90-100 holds
  about 97%. A sparse desaturation tail reaches the 20s and below.
- **Sample shape:** deltas are 0 for 59.9% and ±1 for 28.3%. Distinct values
  per stay run from 11 to 30 (deciles), and the median per-stay mode share is
  0.24.
- **Dominated stays:** 9 stays (2.5%) have one value at ≥80%. Each is a
  ceiling-saturated run of 100 with scattered 99s and dips; none is a constant
  or fill stream. Strict v2's mode_share of 0.746 is the maximum over 6 spaced
  files and comes from one such stay.
- **Cadence and spot check:** offsets show 99.08% of steps at exactly 5
  minutes. One stay (1096127) re-derived with my own parser matched the stored
  bytes exactly.
- **Rights:** I fetched the PhysioNet project page myself and confirmed Open
  Access, ODbL v1.0, HIPAA Safe Harbor de-identification and that 2.0.1 is the
  latest version. The local LICENSE.txt is the ODbL text, and SHA256SUMS lists
  both pinned digests.
- **Novelty:** `novelty.py` found no eICU, SpO2 or sao2 match in local
  recipes, the registry, the ledger or downstream. The type, instrument and
  archive queries each returned 0 members, and the vocabulary has no SpO2
  type. `novelty.py` itself crashes on an unparseable URL in another recipe;
  I ran it through a scratch wrapper that skips bad URLs. That bug should be
  fixed separately.
- **Documentation errors (minor):** they do not affect the data.
  - README "Realized scope" says "the mode is 98"; the measured mode is 100
    (21.49%), with 98 second.
  - README "What is collected" says "mode is 96-97", quoting the prefix probe.
  - The README says 90-100 holds "about 98%"; the measured share is 97.25%.
  - The full-table blank rate is 11.8%, not the 21-29% quoted from the prefix
    probe.

  This report records the measured values.
