# VitalDB Solar8000 end-tidal CO2 uint8 development

## Outcome

Accepted `vitaldb_solar8000_etco2_mmhg_u8` from the VitalDB open dataset
(Seoul National University Hospital, non-cardiac surgery 2016-2017).

The family is intraoperative capnometry. Each sample is the end-tidal CO2
partial pressure (integer mmHg) reported every ~2 s by the GE Solar 8000M
patient monitor's CO2 module during one surgical case. No capnometry or
clinical-monitor numeric trend exists in the local or downstream corpus at
any width. The only earlier VitalDB attempt, `physionet_vitaldb_primus_awp_u16`
(a Draeger airway-pressure waveform), was rejected for byte similarity and
used a different device and quantity. Novelty kind: new quantity. Measured
breadth: OK.

## Source and rights

- Source: VitalDB open-dataset Web API (`https://api.vitaldb.net/`, static
  S3/CloudFront objects last modified 2023-01-21).
- Track index `https://api.vitaldb.net/trks`: 13,857,879 bytes, sha256
  `6bfda7ac524f2f219673b893e7d62e526c45e8f2daa02c47fc4442e613efd0bd`.
- Per-case objects `https://api.vitaldb.net/<tid>`: 6,242 objects, 70,928,625
  bytes, each pinned in `sources.tsv` (sha256
  `023d50538cd1e176e5e3b74014df2a4035c7a3d14bb3585b88dd73d1c08874ec`) by
  caseid, tid, size, MD5 (= S3 ETag) and sha256.
- License: CC BY 4.0. vitaldb.net/dataset states: "The dataset will be
  released to Users under a Creative Commons Attribution 4.0 International
  (CC BY 4.0) license", and permits use "for any purpose, even
  commercially". The open-access PhysioNet copy (vitaldb/1.0.0) is also
  CC BY 4.0. The provider's "Web API OpenDataset" page documents `/trks`
  and `/{tid}` as plain GET endpoints returning gzip CSV.
- Citation: Lee HC et al., Scientific Data 9, 279 (2022).
- The provider de-identified the data under SNUH IRB H-1408-101-605. Only
  the anonymous caseid and the ETCO2 values are used.

## Shape and conversion

The natural record is one surgical case's complete `Solar8000/ETCO2` track.
Selection is the exact track name only; `Primus/ETCO2` and every other
VitalDB track are excluded.

Each object is a gzip CSV with header `Time,Solar8000/ETCO2`. The source
stores the track as float32 holding whole numbers, and the CSV prints
decimal integers. Every one of the 32,727,241 source rows has an integer
token in 0..255 (0 blank, 0 invalid), so writing one uint8 per value is
lossless. Values stay in stored row order. Time is not emitted, and monitor
gaps are not filled.

Cleaning policy, implemented in `build.sh` and independently re-derived in
`verify.sh`:

- A row identical to the row before it (same millisecond timestamp, same
  value) is an export duplicate and is collapsed: 63,596 rows (0.19%) in
  1,282 source cases.
- A case is dropped if it has fewer than 1,000 values (126 cases), a zero
  share above 0.5 (7 cases), or an exact copy of an earlier case's values
  (1 case: 5327 = 1773 with a shifted time axis). 93,781 values are dropped
  in total.

## Accepted output

- Source cases: 6,242; source rows: 32,727,241
- Primary samples: 6,108
- Primary values: 32,569,864
- Primary bytes: 32,569,864
- Minimum sample: 1,002 values
- Median sample: 4,689 values (about 2.6 h)
- Maximum sample: 30,826 values
- Value range: 0-98 mmHg; median distinct values per case: 24
- Mode share per sample: median 0.244, p95 0.437, max 0.720
- Aggregate sample-hash SHA-256:
  `7d2ce8153d4be1ab7a8f710d4585654dcac6fdcf2c56c968bcef899ecfaa5a80`
- zlsim breadth: OK. The nearest family is
  `nasa_pds_stardust_cida_dust_tof_spectra_u8` at distance 0.0867, and its
  compressor loses 3.57% on this data.

## Judge checks

- `gate.py staging/vitaldb_solar8000_etco2_mmhg_u8`: PASS, no warnings.
- `verify.sh`: run by the judge, ok. It re-decoded all 6,242 pinned objects
  with a separate csv-module parser and reproduced the aggregate hash above.
  The driver's `download.latest.log` ends with
  `check-downloads ok tracks=6242 bytes=70928625`. `build.sh` reads only
  local files.
- Bytes, inspected with stdlib Python over all samples:
  - The global histogram is a bell centred on 34 mmHg (33-35 = 37.7% of
    values; 28-45 = 92%).
  - Zeros (2.28%) and ones (0.39%) sit mostly at case start and end.
  - Runs of 3-4 equal values come from 2 s sampling of a per-breath
    reading.
  - The highest mode shares (around 0.7) are short, steady
    controlled-ventilation cases, not fill.
  - Cadence: 99.9% of kept steps are 1.5-2.5 s. There are 14,577 gaps over
    10 s across 5,505 cases, kept unfilled as documented.
- Raw CSV check: case 6273 shows every row doubled with the same
  millisecond timestamp, which supports the exact-duplicate collapse.
- Duplicate scan: content-defined 100-value windows plus 300-value prefix
  and suffix fingerprints.
  - The scan found one truncated provider duplicate the exact-hash rule
    misses: case 5617 (9,582 values) is an exact prefix of case 980
    (17,576 values), with the same first timestamp of 150.16 s. That is
    0.03% of primary values, recorded here and not worth a repair cycle.
  - Other hits were trivial warm-up runs of zero or constant 4.
  - 6,370 rows 2 ms apart survive the collapse (0.02% of steps).
- Rights: the judge fetched vitaldb.net/dataset, the PhysioNet project page
  and the VitalDB Web API OpenDataset docs. The scripts contain no
  credentials.
- Novelty: `novelty.py` (URLs for api.vitaldb.net, vitaldb.net and
  PhysioNet, plus terms) matched only this staging recipe and the rejected
  Primus AWP attempt. `--type`, `--instrument` and `--archive` each
  returned 0, and the vocabulary has no capnometry or respiratory-gas
  quantity.

## Known residuals

- Case 5617 duplicates the first 9,582 values of case 980. A future pass
  could extend the duplicate rule to drop a case whose payload is a
  contiguous substring of another kept case.
- The source is a live API rather than a versioned archive. The per-object
  sha256 pins catch any drift.
