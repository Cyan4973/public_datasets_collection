# SPARC 463 UroMOCA bladder-pressure raw codes uint16 development

## Outcome

Accepted `sparc_463_uromoca_bladder_pressure_raw_codes_u16`. This is the first material in the corpus from the NIH SPARC portal / Pennsieve Discover.

Each sample is the native integer pressure code of the Damaser-lab UroMOCA implanted wireless bladder-pressure sensor. The BluMOCA receiver logged it at about 10 rows/s through LabVIEW, in the CSV column `UroMOCA Pressure`. The recordings come from six female Yucatan pigs and cover ambulatory post-operative days, urodynamic studies, gravity fills, bolus fills and bladder emptying.

Strict v2 rates the family STRONG:
- Nearest family is `noaa_isd_lite` isd_temp, at fdist 0.503, d_bf 0.080 and c_top3 0.759.
- Best bruteforce ratio is 7.82 (`zl.range_pack`), with production gap -8.11%.
- There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- Source: SPARC / Pennsieve Discover dataset 463 v1, *Wireless monitoring of porcine bladder and bowel function*, DOI 10.26275/mame-wudp, published 2025-09-22.
- Access: anonymous versioned GETs from `sparc-prod-aod-discover-publish50-use1/463/files/primary/`.
- Pinning: `scripts/files.tsv` pins 58 included and 5 excluded CSVs, each by S3 key, s3Version, size, Pennsieve composite sha256 (`base64(sha256(sha256(file)))-1`) and exact header layout.
- Download: 58 CSVs, 238,880,590 bytes.
- License: CC BY 4.0.
  - The Pennsieve record says `"license": "Creative Commons Attribution"`, with `embargo: false` and organization SPARC.
  - The DataCite DOI metadata gives `rightsIdentifier: cc-by-4.0` (SPDX), pointing to the CC BY 4.0 legalcode.
  - `download.sh` re-checks the id, version, license, DOI and embargo fields.
- Porcine research data with no personal information.

## Shape and conversion

One natural record is one receiver recording CSV, which is one continuous session. The sample is the `UroMOCA Pressure` column in row order.

How the column is found and checked:
- It is located by exact header name and never confused with `UroMOCA Pressure Calib`.
- There are six header layouts (uromoca5 29, uromoca_colomoca12 19, uds6 7, uds7_time 1, uromoca4_nocalib 1, headerless 1).
- One 2022 file has no header. It is included only after a calibration-identity proof: on at least 99% of rows, field 3 equals `0.05*field2 - 800`.

How the values are converted:
- Each cell goes through `int()` and is asserted to lie in 0..65535, then stored as little-endian uint16.
- Leading and trailing runs of 0 (receiver not yet connected) are trimmed, at most 1,445 values in any file.
- Interior 0 dropouts (617 in total) are kept and counted per sample in the index.
- Corrupted radio codes are kept as recorded: runs of 65263 or 65535, 26214, and saturation at 16383.
- There is no calibration, resampling or concatenation.

Excluded:
- Calibrated pressure, conductance electrodes, ColoMOCA colon channels, catheter reference pressure, infused volume and timestamps.
- The 5 catheter-only CSVs.
- `SD_Card.bin` logs (undocumented fields) and the derivative xlsx files.
- SPARC 473 and the feline datasets.

## Accepted output

- Samples: 58. By subject: Pig8 12, Pig9 10, Pig10 6, Pig13 10, Pig14 9, Pig15 11.
- Primary values: 3,046,267
- Primary bytes: 6,092,534
- Sample size: minimum 1,101 values, median 21,651, maximum 175,564.
- Interior zero dropouts kept: 617. Malformed rows dropped: 0. Recordings dropped: 0.
- Aggregate SHA-256 of the samples concatenated in index order: `4737be77dcfe481e171a79eea31eccc7c8453c72773f6b91e9ec3e6316202429`

## Judge checks

- **Gate and verify:** `gate.py` passed with no warnings, and I ran `verify.sh` myself: 58 samples, 3,046,267 values, 6,092,534 bytes. `build.sh` reads only `.data/downloads`, and the download log shows all 58 files validated by size, checksum and header.
- **Value ranges:** I decoded all 58 samples with `struct '<H'`. Physiological codes sit at 13.4k-16.2k, and 99% of values fall in the 13k-16k buckets. Per sample, zero deltas are 32-86% (sample-and-hold), order-0 entropy 4.2-9.4 bits and delta entropy 0.9-4.2 bits. The highest modal share is 0.426.
- **Sampling rate:** every timestamped CSV runs at 10.0 rows/s. The no-time UDS files show the same hold fraction as sessions from the same day, so the cadence is consistent.
- **Duplicates:** hashing 200-value windows at any offset found 0 matches across samples. Recordings from the same day are back-to-back in time and do not overlap.
- **Raw versus calibrated:** fitting Calib against the code gives per-session affine maps, some re-zeroed mid-session. In 2022 the map is exactly `0.05*code - 800`; for the headerless file the residual is 0. This confirms the emitted column is the stable raw code.
- **Glitch codes:** they are device and receiver fault codes covering at most 2.7% of any sample, and the manifest documents them.
- **Rights:** I re-fetched the Pennsieve record live and queried DataCite (cc-by-4.0). No script contains credentials.
- **Novelty:** `--terms`, `--type`, `--instrument` and `--archive` show no prior SPARC/Pennsieve family and no bladder or implant-pressure family, locally or in downstream `le-u16`.
  - `novelty.py --url` crashes inside the tool (ValueError: Invalid IPv6 URL). A grep fallback over `datasets/`, the registry and the ledger found no Pennsieve or SPARC-bucket source.
  - The nearest physiological-pressure family is `physionet_charis_icp_i16`, a different organ, sensor and cadence. The label is new_source, not new_modality.
- **Minor discrepancy:** the builder summary gives the sample range as "2,646 to 149,683". The realized range is 1,101 to 175,564. The manifest makes no range claim, so nothing needs repair.
