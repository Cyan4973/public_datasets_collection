# PRIDE PXD075740 LTQ Orbitrap XL MS1 profile intensity (float32)

One sample per Orbitrap MS1 **profile** spectrum: the stored `intensity array`
(MS:1000515), in stored m/z order. It comes from the mid-gradient window of 24
LC-MS/MS runs of the CC0 PRIDE project
[PXD075740](https://www.ebi.ac.uk/pride/archive/projects/PXD075740)
(Trypanosoma cruzi histone PTMs under nutritional stress). All runs were
acquired on one Thermo LTQ Orbitrap XL (serial SN 01814 B) in May-June 2019.

## Source and license

- PRIDE v3 project record: `"license" : "Creative Commons Public Domain (CC0)"`,
  instrument `LTQ Orbitrap`, published 2026-08-26. `download.sh` re-fetches the
  record and fails unless the license value is exactly that string.
- Files: `http://ftp.pride.ebi.ac.uk/pride/data/archive/2026/08/PXD075740/`.
  This is plain HTTP, because HTTPS to this host answered `503 from proxy after
  CONNECT` during probing. Byte ranges work (HTTP 206). The host is flaky:
  sporadic 403, 502 and truncated transfers were seen, so every fetch retries.
- PRIDE publishes no checksums. Every piece is therefore pinned in
  `scripts/runs.tsv`:
  - file size (PRIDE files API)
  - `indexListOffset` and the ProteoWizard-embedded whole-file SHA-1 (from the
    file tail)
  - spectrum count
  - SHA-256 of the 32 KiB header and of the index tail
  - spectrum window and its byte offsets
  - SHA-256 of each data range. `download.sh` writes these to
    `range_checksums.tsv` on the first download (2026-12-21). They are now
    copied into `runs.tsv`, and download, build and verify enforce them (a
    missing or malformed pin is fatal).

## Selection (bounded, at natural boundaries)

The project has 48 indexedmzML runs (0.43-1.68 GB each, 52.9 GB total). They
cover 24 sample conditions × 2 replicates, and the two replicates are adjacent
when sorted by name. The condition codes are 3D1-3, 5D1-3 and ST1-3 in gel and
solution digests, plus ST16h, ST26h and ST36h in gel and solution.

- **Runs**: every other mzML sorted by name (`mzML[0::2]`), which is one
  replicate per condition: 24 runs. `download.sh` checks that the pinned list
  still equals this rule on the live listing.
- **Window per run**: the spectra with index in `[floor(0.40 N), floor(0.50 N))`,
  where N is the number of spectra in the run (10,997-14,859). The indexedmzML
  `<indexList>` gives the exact byte offset of every `<spectrum>`, so the range
  `[offset(first), offset(stop) - 1]` holds only complete spectra. Nothing is cut
  and nothing is sharded. The window lies in the stable DDA cycle in the middle of
  the gradient: probed MS1 scan start times were 47.6-59.5 min in three runs. Each
  cycle is about 1 Orbitrap MS1 followed by ~10 ion-trap CID and Orbitrap HCD
  MS2 scans.
- Download: 24 × 32 KiB headers + 28.1 MB of index tails + 1,439 MB of spectrum
  ranges (32,283 spectra), about 1.47 GB in total. Whole runs are never fetched.

## What is emitted

- Kept: ms level 1, `MS1 spectrum`, `positive scan`, `profile spectrum`, filter
  exactly `FTMS + p NSI Full ms [300.00-2000.00]` (R = 60,000). Any MS1 spectrum
  with another filter (SIM, zoom, another range) is fatal, so the material stays
  one regime.
- Skipped: all MS2 spectra (`ITMS + c ... cid35` and `FTMS + c ... hcd35`
  centroid peak lists).
- Array declarations must be exactly {64-bit float, zlib, m/z or intensity}.
  Decoded length must equal `defaultArrayLength`. m/z must be finite, strictly
  increasing and within [250, 2100]. It is decoded only to validate and is not
  emitted: m/z is the material of `pride_pxd077146_exploris_ms1_profile_mz_f64`.
- **Width**: the intensities are declared 64-bit, but they are Thermo
  single-precision values widened by msconvert. Build and verify fail unless
  every value round-trips exactly through binary32, so float32 is lossless.
- Output: `samples/<id>/ltq_orbitrap_ms1_profile_intensity_f32/<condition>_scan<NNNNN>.bin`,
  raw little-endian float32. Index rows also record source file, native id,
  spectrum index, scan start time (minutes), zero count, and min/max computed
  from the stored float32.

## Probe facts (2026-12-21)

- Mid-gradient MS1 spectra have 12k-38k points, with ~45-53% exact zeros.
  Peaks are shaped runs of a few points between zero runs. Every value probed
  was float32-exact.
- Apex intensities are heavy-tailed. Gel-digest runs reach ~6e6-3e7 and
  solution-digest runs ~3e8-7e8. Both are the same quantity (detector counts),
  instrument and method; solution digests simply load more material. The
  minimum non-zero value is of order 1.
- Pre-download estimate was ~3,100 samples / ~70M values (~280 MB); the
  realized spectra are longer than the probed ones (see below).

## Realized build (2026-12-21)

- 24 runs, 32,283 window spectra: 3,223 MS1 profile spectra emitted (109-237
  per run), the rest MS2 centroid spectra skipped. No empty MS1 spectra, no
  policy violations, every intensity float32-exact.
- 3,223 samples, 107,725,229 float32 values, 430,900,916 bytes. Points per
  spectrum 7,955-81,304 (median 32,272). 50.6% of the values are exact zeros.
  No byte-identical duplicate samples.
- Scan start times 47.6-71.5 min (mid LC gradient in every run).
- Per-spectrum maximum intensity ranges from 3.0e5 to 8.4e8 (median 1.06e7).
  Gel runs (1,724 samples): median per-spectrum max 5.2e6, top 1.5e8.
  Solution runs (1,499 samples): median 3.2e7, top 8.4e8. Same quantity,
  instrument and method; the solution digests load more material.
- Strict v2 (`zlsim.py gate`, builder pre-check): verdict OK. The nearest family
  is `nd:h1_Mimpbk_r` (fdist 0.147, d_bf 9.5%, c_top3 11.9%, so not a
  clone). No local PRIDE/zenodo MS family is among the 10 nearest. The
  production gap is -0.11%, and the best operation is `zl.sparse_num`.

## Scripts

- `download.sh`: license, listing and size gates; a liveness check; then per
  run it fetches the header, index tail and data range with a manually resumed
  range fetcher. It appends only on HTTP 206, and `--max-filesize` = remaining
  bytes makes curl refuse a server that ignores Range. Each piece is validated
  with `scripts/ltq_ms1.py check-*` before acceptance: pins, recomputed window,
  index offsets, and the full spectrum policy via the line decoder. A failing
  piece is moved aside as `*.rejected` and the script exits.
- `build.sh`: runs the synthetic self-test (policy rejections, truncation, both
  decoders), then extracts with the ElementTree decoder, splitting each range at
  the index offsets.
- `verify.sh`: re-checks all pins and re-decodes with the independent
  line-streaming regex decoder, which does not use the index offsets. It compares
  every index row and sample SHA-256 and the directory listing, then re-applies
  the floors, the 1 GB cap, constant-sample, duplicate and zero-fraction guards,
  and checks the manifest totals.
