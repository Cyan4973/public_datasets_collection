# VitalDB Solar8000 end-tidal CO2 trends (uint8 mmHg)

One uint8 series per surgical case: the complete `Solar8000/ETCO2` track
(end-tidal CO2 partial pressure in integer mmHg, ~2 s cadence) recorded from
the GE Solar 8000M patient monitor's CO2 module during non-cardiac surgery at
Seoul National University Hospital, 2016-2017, from the VitalDB open dataset.

## Source and license

- VitalDB open dataset, <https://vitaldb.net/dataset/>, served by the public
  API `https://api.vitaldb.net/` (static S3 objects behind CloudFront, last
  modified 2023-01-21).
- License: CC BY 4.0. Quote from vitaldb.net/dataset: "The dataset will be
  released to Users under a Creative Commons Attribution 4.0 International
  (CC BY 4.0) license." The terms permit sharing and adaptation for any
  purpose, even commercially. Credit VitalDB, link the license, indicate
  changes, and do not attempt re-identification. The PhysioNet copy
  (physionet.org/content/vitaldb/1.0.0) is also CC BY 4.0.
- Citation: Lee HC et al., "VitalDB, a high-fidelity multi-parameter vital
  signs database in surgical patients", Scientific Data 9, 279 (2022).
- The provider de-identified the data under SNUH IRB approval
  H-1408-101-605. Only the anonymous case number and the ETCO2 numbers are
  used here.

## Resources (pinned)

| resource | pin |
| --- | --- |
| `https://api.vitaldb.net/trks` (gzip CSV `caseid,tname,tid`) | 13,857,879 B, sha256 `6bfda7ac...0bd` |
| `https://api.vitaldb.net/<tid>` for the 6,242 rows with `tname == "Solar8000/ETCO2"` | `sources.tsv` (sha256 `023d5053...74ec`): caseid, tid, byte size, MD5 (= S3 single-part ETag), body sha256; 70,928,625 B total |

`sources.tsv` was resolved on 2026-11-30 from the trks snapshot (exactly one
`Solar8000/ETCO2` tid per case, 6,242 of 6,388 cases) and HEAD requests for
size and ETag. Probe GETs confirmed body MD5 = ETag. The per-object sha256
column was added from the first full download (2026-11-30, every object
matched its pinned size and MD5). The bodies are gzip bytes
even when no `Content-Encoding` header is sent (5,282 objects send none,
960 send `gzip`). curl runs without `--compressed`, so the stored file is the
S3 object byte for byte. Total download: 84,786,504 bytes.

Only the exact track name `Solar8000/ETCO2` is used. `Primus/ETCO2` (a Draeger
ventilator gas analyser with different sampling) and every other VitalDB track
are excluded.

## Scripts

- `download.sh`: fetches and checks the trks snapshot (size and sha256), then
  fetches the 6,242 objects with 4 parallel curl workers. Each file is
  retried and resumes on re-run: files that already match their pinned size,
  MD5 and sha256 are kept. A file is rejected unless its size, MD5, sha256
  and gzip magic all match, so S3 AccessDenied XML is rejected too. A final Python pass checks
  that the trks `Solar8000/ETCO2` selection equals `sources.tsv`, that every
  object decompresses to the header `Time,Solar8000/ETCO2`, and that the byte
  total matches. It writes per-file sha256 values to
  `downloads/<id>/download_ledger.tsv`.
- `build.sh`: runs `scripts/vitaldb_etco2.py selftest`, then `build`. It
  writes `samples/<id>/solar8000_etco2_mmhg_u8/case_<caseid>.bin`,
  `index/<id>/samples.jsonl`, and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_etco2.py` decodes every source object again
  with a separate parser (`csv` module) and re-applies the policy. It checks
  that sample bytes, hashes, per-case counts, min/max/distinct/zero/mode
  statistics, drop counts, stats and manifest totals agree. It rejects
  duplicate payloads, constant series and output below the floor.

## Conversion and policy

- Decode steps: gunzip, then strict ASCII. The header must be exactly
  `Time,Solar8000/ETCO2`. Every row must have two fields, and Time must be a
  finite float. Lines end in LF; a trailing CR is tolerated.
- A value token that is a decimal integer in 0..255 is kept as one uint8,
  in stored row order. The source is float32 holding integer values, so the
  narrowing is exact.
- Blank value fields are skipped and counted. Any other token is skipped and
  counted as invalid; the build fails if invalid tokens exceed 0.1% of
  non-blank rows overall. Probes found none of either.
- Zeros (and low values such as 1) mean monitor disconnection, apnoea or an
  interrupted sampling line. They are kept in place. Time gaps are not
  filled, and Time is not emitted.
- Adjacent exact duplicate rows are collapsed. A row identical to the row
  just before it (same Time token, same value token) is the same reading
  exported twice: the timestamp is identical to the millisecond on a ~2 s
  cadence. It is skipped and counted (`duplicate_rows` per case). The full
  download has 63,596 such rows (0.19% of rows) in 1,282 cases. In the worst
  cases (for example 6273, 3663, 6194) nearly every row is doubled, so keeping
  them would have repeated each value. The download has no other
  non-increasing time steps: no backward steps, no same-time rows with
  different values, no non-adjacent repeats. After collapsing,
  `time_nonincreasing_steps` is 0 in every emitted case, and verify
  re-derives both counts.
- Case selection: emit a case only if it has at least 1,000 kept values
  (about 33 min), a zero share of at most 0.5, and at least two distinct
  values. A case whose emitted bytes equal those of an earlier (lower
  caseid) kept case is dropped as `duplicate_payload_of_earlier_case`. This
  happens once: case 5327 has the same 4,070 values as case 1773, with the
  time axis shifted (2.6-8,958.7 s vs 459.2-9,415.3 s), so it is a provider
  duplicate recording. Dropped case ids are listed by reason in
  `ingest_stats.json`.
- Each index row records the source case and tid, the blank and invalid
  counts, min, max, distinct values, zero count, mode value and mode share.
  The stats report the median, p95 and maximum mode share, and the number of
  samples with a mode share above 0.35.

## Realized output (build 2026-11-30)

- 6,242 source cases and 32,727,241 source rows. There were 0 blank and 0
  invalid tokens, and 63,596 duplicate rows were collapsed.
- Dropped cases: 126 shorter than 1,000 values, 7 with a zero share above
  0.5, and 1 duplicate payload (134 in total, 93,781 values).
- Emitted: 6,108 samples, 32,569,864 values = bytes. Length ranges from
  1,002 to 30,826 values (median 4,689, about 2.6 h).
- Values run from 0 to 98 overall. The median case has 24 distinct values.
- Mode share per sample: median 0.244, p95 0.437, max 0.720. 984 samples
  are above 0.35 and 119 above 0.5. In most cases the mode is the steady
  ETCO2 under ventilation: the most common modes are 34, 33 and 35 mmHg.
  Only 80 samples have 0 as their mode, and only 6 of those have a mode
  share above 0.35. Per-case `mode_value` and `mode_share` are in the index.
- Sample-hash aggregate:
  `7d2ce8153d4be1ab7a8f710d4585654dcac6fdcf2c56c968bcef899ecfaa5a80`.

## Caveats

- The alphabet is narrow: about 10-45 distinct values per case, and an
  order-0 entropy of about 3.4 bits. `zlsim.py gate` gives verdict OK, not
  STRONG. The own compressor's ratio is 10.9. The nearest family is the
  Stardust CIDA dust TOF spectra (u8) at feature distance 0.087. Its
  compressor loses 3.6% on this data, just above the 3% redundancy
  threshold. The household-power and ASOS dew-point families are at
  distance 0.107-0.12.
- The API is a live endpoint, not a versioned archive. The objects have not
  changed since 2023-01-21, and the pins catch any drift.
- One source and one track. Sibling VitalDB tracks (SpO2, HR, BIS, Primus
  gases and so on) are not proposed as extra families.
