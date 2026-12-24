# BARREL campaign-4 USPC 10 ms bremsstrahlung X-ray spectrum counts (uint8)

NASA BARREL (Balloon Array for Radiation-belt Relativistic Electron Losses)
flew 8 balloon payloads (4A-4H) from Esrange, Sweden, in August 2016
(campaign 4). Each carries a NaI(Tl) scintillation X-ray spectrometer. It
detects the bremsstrahlung X-rays produced when radiation-belt electrons
precipitate into the atmosphere. The Level-2 **USPC** ("Ultra Fast Spectra")
product records a 30-channel raw spectrum every 10 ms. Its zVariable `Counts`
is a native `CDF_UINT1 [30]` array of photon counts per channel per
accumulation.

This recipe emits exactly that variable, unchanged: one uint8 sample per
payload-day CDF, kept records in stored order, 30 channel bytes per record.

| item | value |
|---|---|
| source | NASA SPDF CDAWeb `barrel/l2/<4a..4h>/uspc/bar_4X_l2_uspc_YYYYMMDD_v10.cdf` (fetched from SPDF's public HDRL S3 mirror) |
| license | CC0-1.0 (DataCite rightsList of all 8 USPC DOIs; NASA Science Data license) |
| files | 13 of the 16 campaign-4 USPC daily files (`sources.tsv`); 3 largest excluded (`excluded.tsv`) |
| download | 336,915,026 bytes |
| primary series | `uspc_xray_counts_u8`, uint8 |
| output (realized) | 13 samples, 24,833,638 records, 745,009,140 values / bytes |

## Selection

USPC exists from campaign 4 on. Only campaign 4 is used; campaigns 5-7 and the
fspc / mspc / sspc products (other cadences and modes) are not mixed in. Each
of the 8 payloads has 2 daily files (16 in total, 1,180,026,600 bytes of Counts
if all were kept, above the 1 GB cap). The 13 files with at most 3,891,758
records are kept, and every payload keeps at least one day. Excluded, by
record count:

| file | size | records |
|---|---|---|
| bar_4d_l2_uspc_20160822_v10.cdf | 58,535,330 | 4,591,581 |
| bar_4g_l2_uspc_20160830_v10.cdf | 60,463,583 | 4,611,564 |
| bar_4c_l2_uspc_20160822_v10.cdf | 69,750,387 | 5,297,437 |

## Decode

`scripts/cdf3.py` is a pure-stdlib CDF v3 reader, copied unchanged from
accepted IMAP recipes. It walks CDR -> GDR -> zVDR chain and the VXR tree
(VXRnext chain + nested VXRs) to VVR / CVVR leaves, checks the per-variable
CPR is GZIP (type 5), and gunzips each CVVR with exact-length checks. Raw VVRs
mixed among CVVRs are accepted. Leaves must cover records 0..MaxRec
contiguously, so sparse records, gaps and virtual pad records are rejected.
`scripts/barrel_uspc.py` adds the structural checks (globals, Counts
type/shape/attributes, record count, EPOCH, energy, HalfAccumTime = 5 ms) and
the policy. `scripts/verify_samples.py` is a second, independent CDF walker
used by `verify.sh`.

## Record / day policy (build and verify)

- A record is dropped if EPOCH = FILLVAL (`epoch_fill`), if any Counts = FILLVAL
  255 (`counts_fill`), or if any Counts > VALIDMAX 100 (`counts_above_validmax`).
  None occurred in the probe file 4A 2016-08-13.
- Zeros are genuine counts and are kept. About 75% of values are 0 (the probe
  file has 74.7%). Per-sample `zero_fraction` is in the index, and files with
  >= 80% zeros are listed in `ingest_stats.json`. They are reported, not
  filtered.
- A day yields no sample if < 1,000 records are kept or the stream is
  degenerate (< 3 distinct values, max < 3, one value > 99%).
- No altitude filter: per the file TEXT, USPC is not altitude-filtered, so
  ascent records below 25 km are included.

## Probe (4A 2016-08-13, 5.1 MB, 361,830 records)

Counts span 166 GZIP CVVRs with no raw VVRs. Histogram: 0: 8,110,070,
1: 2,107,095, 2: 495,906, 3: 113,222, 4: 23,533, 5: 4,295, 6: 673, 7: 96,
8: 9, 10: 1. Per-channel mean falls from 0.98 (ch 0) to 0.07 (ch 29). Energy
edges run ~57-339 keV with 393 distinct per-record edge rows (gain tracking).
EPOCH is strictly increasing, 10 ms steps with some 50-60 ms gaps.

## Realized build (2026-12-24)

- 13 samples, 24,833,638 records kept of 24,833,638, 745,009,140 bytes
  (equal to the manifest). Median sample 56,149,590 values.
- Counts span 11,372 GZIP CVVRs (all gzip level 6) and 0 raw VVRs.
- Record drops: epoch_fill 0, counts_fill 0, counts_above_validmax 0. Day drops: none.
  Non-increasing EPOCH steps: 0 in every file.
- Values span 0..29 (30 distinct values pooled). Pooled shares: 0 78.0%,
  1 17.2%, 2 3.5%, 3 0.83%, >= 4 0.5%. Per-file max ranges from 7 to 29.
- Per-file zero share is 0.731-0.833. 5 files are >= 80% zeros (4A 0814,
  4B 0817, 4F 0828, 4F 0829, 4H 0831): reported, not filtered.
- Strict v2 (`tools/autocollect/strict_v2.py gate`): verdict OK, no
  redundant series. best_bf 9.88 (top op `zl.sparse_num`), gap_pct +0.04
  (production at parity). Nearest neighbour is the TR training family
  `cms__collection1._0.Electron_lostHits`: fdist 0.171 (threshold 0.15), but
  d_bf 0.034 and c_top3 0.049 are both under their thresholds. On the
  compression side it is therefore close to that sparse small-count CMS
  column. Its fill warning fires (sampled mode_share 0.821).

## Scripts

- `download.sh`: self-test, license evidence (8 DataCite JSON + NASA license
  page), liveness range GET, then resumable curl of each pinned file. Each file
  is checked for size, S3 ETag, structural CDF validity and a full Counts
  decode, then its SHA-256 is recorded.
- `build.sh`: self-test, then `barrel_uspc.py build`. It writes samples,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: self-test, then independent re-derivation with byte equality,
  index fields, drop accounting, degeneracy, floors and manifest totals.

Risks: the material is sparse, low-mean Poisson counts with ~1 bit of order-0
entropy, so it may sit near other sparse 8-bit count families in Strict v2. The
30-channel spectral periodicity is its distinguishing structure.
