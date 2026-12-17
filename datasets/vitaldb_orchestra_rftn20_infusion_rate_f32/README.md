# VitalDB Orchestra remifentanil 20 ug/mL infusion rate (float32 mL/h)

One native float32 series per surgical case: the complete
`Orchestra/RFTN20_RATE` track (remifentanil 20 ug/mL syringe infusion rate,
mL/h) reported by the Fresenius Kabi Orchestra Base Primea
target-controlled-infusion (TCI) workstation during non-cardiac surgery at
Seoul National University Hospital, from the VitalDB open dataset.

This is a drug-delivery actuator rate, not a physiological signal. The trace
is piecewise-constant. It is 0 while the pump is idle or stopped, sits on
bolus or syringe-fill plateaus (typically 400-500 mL/h, up to about 1,200),
and makes frequent small model-driven TCI maintenance steps (about 5-60 mL/h).

## Source and license

- VitalDB open dataset, <https://vitaldb.net/dataset/>, served by the public
  API `https://api.vitaldb.net/` (static S3 objects behind CloudFront, last
  modified 2023-01-21).
- License: CC BY 4.0. Quote from vitaldb.net/dataset: "The dataset will be
  released to Users under a Creative Commons Attribution 4.0 International
  (CC BY 4.0) license." The accepted recipe `vitaldb_solar8000_etco2_mmhg_u8`
  cites the same evidence. The PhysioNet copy
  (physionet.org/content/vitaldb/1.0.0) is also CC BY 4.0.
- Citation: Lee HC et al., "VitalDB, a high-fidelity multi-parameter vital
  signs database in surgical patients", Scientific Data 9, 279 (2022).
- The provider de-identified the data (SNUH IRB H-1408-101-605). Only the
  anonymous case number and the rate numbers are used.

## Resources (pinned)

| resource | pin |
| --- | --- |
| `https://api.vitaldb.net/trks` (gzip CSV `caseid,tname,tid`) | 13,857,879 B, sha256 `6bfda7ac...0bd` (same snapshot as the ETCO2 recipe) |
| `https://api.vitaldb.net/<tid>` for the 4,773 rows with `tname == "Orchestra/RFTN20_RATE"` | `sources.tsv` (sha256 `0f8ddee5...7334`): caseid, tid, byte size, MD5 (= S3 single-part ETag); 317,556,218 B total |

`sources.tsv` was resolved on 2026-12-16 from the trks snapshot (exactly one
`Orchestra/RFTN20_RATE` tid per case, 4,773 of 6,388 cases) and HEAD requests
for Content-Length and ETag (all 4,773 answered, all single-part ETags, all
last-modified 2023-01-21). In 25 probe GETs the body MD5 matched the ETag.
Expected download: 331,414,097 bytes, plus a ~0.5 MB ledger.

Only the exact track `Orchestra/RFTN20_RATE` is used. These tracks are
excluded:
- `RFTN50_*` (69 cases): 50 ug/mL syringe, a different rate scale.
- `PPF20_*`: propofol, a different drug and dosing model.
- `RFTN20_VOL`: a dense cumulative volume curve.
- `RFTN20_CE/CP/CT`: simulated effect-site and plasma concentrations.
- Other Orchestra drug channels: a few to 281 cases each.

## Scripts

- `download.sh`:
  - Fetches the trks snapshot and checks its size and sha256.
  - Fetches the 4,773 objects with 4 parallel curl workers, retrying each
    file. Stall detection uses `--speed-limit`/`--speed-time`; there is no
    hard timeout.
  - Keeps files that already match their pinned size and MD5, so a re-run
    resumes.
  - Rejects a file unless its size, MD5 and gzip magic all match. This also
    rejects S3 AccessDenied XML.
  - Exits non-zero if any tid is still missing after retries. The scope is
    never shrunk silently.
  - A final Python pass checks that the trks selection equals `sources.tsv`,
    that every object decompresses to the header `Time,Orchestra/RFTN20_RATE`,
    and that the byte total matches. It writes `download_ledger.tsv` with a
    sha256 per file.
- `build.sh`: runs `scripts/vitaldb_rftn20.py selftest` on synthetic tracks,
  then `build`. Outputs:
  - `samples/<id>/orchestra_rftn20_rate_ml_per_h_f32/case_<caseid>.bin`
  - `index/<id>/samples.jsonl`
  - `filtered/<id>/ingest_stats.json`
- `verify.sh`: `scripts/verify_rftn20.py` is a separate parser (the `csv`
  module plus `array('f')` packing). It re-decodes every source object and
  re-applies the policy. It then checks that sample bytes, hashes, per-case
  statistics (computed on the stored float32), drop counts, stats and
  manifest totals all agree. It rejects duplicate payloads, constant or
  all-zero series, output below the floor, and a population zero share above
  0.5.

## Conversion and policy

- gunzip, then strict ASCII. The header must be exactly
  `Time,Orchestra/RFTN20_RATE`. Rows end in CRLF (LF is also accepted). Each
  row must have two fields, and Time must be a finite float.
- The value token is parsed with `float()`. A finite value >= 0 is kept in
  stored row order as little-endian IEEE-754 binary32 (`struct '<f'`).
- Every kept value must round-trip exactly through binary32, or the build
  fails. The CSV prints float32 values expanded to double reprs (for example
  `21.41900062561035`), so the stored f32 equals the recorded value. In
  311,755 probe values, 100% were f32-exact, and every one was the binary32
  rounding of a 0.001 mL/h decimal.
- Blank value fields are skipped and counted. Unparsable, non-finite or
  negative tokens are skipped and counted as invalid, and the build fails
  above 0.1% of non-blank rows. Probes found none.
- Adjacent exact duplicate rows (same Time and value tokens) are collapsed
  and counted, as in the ETCO2 recipe. Probes found 1 in 311,755 rows.
- Zeros (pump idle or stopped) are kept in place. Time gaps are not filled,
  and Time is not emitted. The per-case median dt is recorded in the index
  as metadata only.
- Case selection: emit a case only if it has at least 1,000 kept values, a
  zero share of at most 0.5 (more means a mostly idle pump, which is padding),
  and at least two distinct values. A case whose emitted bytes equal those of
  an earlier kept case is dropped. Dropped case ids are listed by reason in
  `ingest_stats.json`.

## Probe statistics (25 random cases, 2026-12-16)

- Length: 1,491-22,270 values per case, median 14,218.
- Zero share: 0.07-0.43 per case, 0.21 over the population. The f16
  round-trip share is about equal to the zero share, because non-zero rates
  are almost never f16-exact.
- Distinct values: 233-1,339 per case.
- Changes: a value changes at about 6-9% of rows in 1 s cadence cases, and
  at about 24-31% of rows in 10 s plus event cadence cases. The data is
  run-heavy.
- Cadence (median dt): 22 cases at about 1 s, 2 at 1.5-5 s, 1 at 10 s or
  more. Both cadence settings record the same device quantity.

## Realized output

Build of 2026-12-16 (`filtered/<id>/ingest_stats.json`):

- Source: 4,773 cases with 59,079,518 data rows. All tids were downloaded
  and passed their pins (none missing).
- Emitted: 4,474 samples, 56,444,149 float32 values, 225,776,596 bytes.
  Aggregate sha256 of the sample sha256s is `08b6ca4a…0882`.
- Dropped: 268 cases with zero share above 0.5 (mostly idle pump) and 31
  cases with fewer than 1,000 values. No case was single-valued or a byte
  duplicate.
- Rows skipped: 45,705 adjacent exact duplicate rows, in 50 cases. There
  were 0 blank and 0 invalid tokens. Every kept value was binary32-exact.
- Length per case: 1,001-84,931 values, median 10,721.
- Zero share over the population: 0.181, median 0.180 per case.
- Mode share per case: median 0.18, p95 0.42, max 0.81.
- Distinct values per case: median 720. Change fraction: median 0.066.
- Cadence by median dt: 4,321 cases at 1.5 s or less, 148 at 1.5-5 s, 5 at
  5 s or more. 16 cases have non-increasing Time steps; the stored row order
  is kept.
- Range: 0 to 538,976.25. Only 4 cases contain a value above 1,500 mL/h,
  each as a single isolated row: case 1655 (538,976.25), 2679 (11,677.78),
  3549 (10,726.45) and 1113 (4,780.37). These are device or recording
  glitches. They are kept as stored, because the recipe does not edit
  values.
- 300-case subsample (3.84 M values): 100% sit on the binary32 rounding of
  a 0.001 decimal, and 19.2% round-trip through float16. Zeros alone are
  18.3%, so non-zero rates are almost never f16-exact and the float32 width
  is not hollow.

## Caveats

- Run-heavy, piecewise-constant data, with about 20% exact zeros. Strict v2
  may find quantized float32 neighbours, and the gate result decides.
- The values sit on a 0.001 mL/h decimal lattice. A fixed-point int32
  (milli-mL/h) form would also be possible, but the native storage is
  float32 and the recipe keeps it unchanged.
- This is the second recipe from the VitalDB API, after the u8 Solar8000
  ETCO2 trend. It uses a different device, quantity, width and set of
  source objects.
- The API is a live endpoint, not a versioned archive. The objects have not
  changed since 2023-01-21, and the size and MD5 pins catch any drift.
