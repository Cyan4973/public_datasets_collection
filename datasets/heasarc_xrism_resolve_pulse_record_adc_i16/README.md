# XRISM Resolve microcalorimeter raw pulse records (int16)

Raw digitized waveforms of single X-ray photon absorptions in the 6x6
microcalorimeter array of **XRISM Resolve** (JAXA-led X-ray mission with NASA
participation, launched 2023). Each sample is one row of the Level-1 unfiltered
pulse-record event file `xa<obsid>rsl_a0pxpr_uf.evt.gz`: its `PULSEREC`
column, 1040 signed 14-bit ADC codes (`TFORM44 = '1040I'`, comment
`8 pre-samples + noise data + 8 post-samples`), written as little-endian int16
with unchanged values.

Waveform shape: the baseline sits near -4060 ADU for about 140 pre-trigger
samples (`PRE_TRIG_LEN_H = 140`). The signal then rises fast to a peak that
scales with photon energy, followed by a bipolar thermal relaxation lasting
about 1000 samples. One sample is one 80 us PSP tick. Bright events clip at
-8192 and 8191.

## Source and license

- Archive: HEASARC `https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs/<d>/<obsid>/resolve/event_uf/`.
  HEASARC is the NASA distributor of the ISAS/JAXA DARTS dataset
  [darts:xrism-data](https://darts.isas.jaxa.jp/en/datasets/darts:xrism-data).
- License: the [ISAS/JAXA Data Policy](https://www.isas.jaxa.jp/en/researchers/data-policy/).
  The DARTS page names the Copyright Holder as `ISAS/JAXA` and links this
  policy as the license. The policy text includes:
  - "open data can be used free of charge, either for commercial or
    non-commercial purposes. They may be copied, forwarded or modified"
  - it asks users to indicate the origin as ISAS/JAXA and to describe any
    modification
  - it says the rules follow the Government of Japan Standard Terms of Use 2.0
    and are "compatible with Creative Commons BY 4.0"

  HEASARC's policy states: "HEASARC materials are all available freely for
  your use".
- Attribution: origin **ISAS/JAXA** (XRISM Project Team), distributed by
  HEASARC/GSFC/NASA. Modification: only the `PULSEREC` column of the selected
  rows is extracted and byte-swapped from FITS big-endian to little-endian.
  There is no rescaling, baseline subtraction or trimming.
- Proprietary observations (`*.evt.gz.gpg`, GPG-encrypted) are never fetched.

## Selection (`discover.sh`, pinned in `sources.tsv` on 2026-12-21)

1. The HEASARC listings hold 498 obsids. 395 of them have a public
   `rsl_a0pxpr_uf.evt.gz` file, 103 have only a proprietary `.gpg` file, and
   none lack a pxpr file.
2. 378 of the public files are at least 10 MB. Sorted by obsid, 60 of them are
   taken at indices `floor((2i+1)*378/120)`. That gives 12 obsids from `obs/0`,
   13 from `obs/1`, 22 from `obs/2`, 9 from `obs/3`, 4 from `obs/9`, and none
   from `obs/4`, which only holds 5.
3. Each chosen file is HEADed to pin its `Content-Length` and `Last-Modified`.

The targets span the calibration and performance-verification phases
(supernova remnants, clusters, X-ray binaries, AGN, and the comet C/2025 N1).

## Pipeline

- `download.sh` fetches bytes `0-2999999` of each pinned file, 60 x 3 MB =
  180 MB in total. The full files would be 19.8 GB. It rejects a prefix in
  any of these cases:
  - the `Content-Range` total differs from the pinned size, meaning the file
    was reprocessed
  - the prefix is not gzip
  - the FITS header does not start with `SIMPLE  =  T`
  - `TELESCOP`/`INSTRUME` is not `XRISM`/`RESOLVE` in both HDUs
  - the second HDU is not a BINTABLE `EVENTS` with `DATAMODE PX_PULSEREC`
  - `NAXIS1` is not 3898 or does not match the TFORM-derived row width
  - fewer than 800 complete rows can be kept

  It then writes `SHA256SUMS`.
- `build.sh` first runs the parser self-test (`scripts/xrism_pxpr.py`) on a
  synthetic BINTABLE, a truncated gzip stream, a multi-member gzip and a
  wrong-instrument header. Then, for each prefix:
  - inflate it with `zlib.decompressobj(31)` and drop the incomplete final row
  - walk the headers and compute column offsets from all 66 TFORMs (`X`
    columns take `ceil(bits/8)` bytes)
  - keep the first 800 rows in file order that satisfy all of: `PULSEREC_MODE == 0`
    (ADC samples), `RECORD_LEN == 1024`, `EXP_WORD_LEN == 1040`,
    `ERR_CNT == 0` and `ITYPE` in Hp/Mp/Ms/Lp/Ls, with a non-constant waveform
  - write each kept row as
    `samples/<id>/xrism_resolve_pulserec_i16/<obsid>/<obsid>_r<row>.i16`
    (2,080 bytes)

  The index adds `obsid`, `source_row`, `itype`, `pixel`, `min`/`max` (from
  stored values) and `sha256`. `filtered/<id>/selection.tsv` records reject
  counts per observation and a sha256 of the kept records.
- `verify.sh` (`scripts/verify_pxpr.py`) re-derives every record with its own
  `gzip.GzipFile` decoder and its own card-regex/TFORM walker, then checks:
  - every sample byte for byte, plus the index, selection and `SHA256SUMS`
  - no duplicate records
  - values within -8192..8191, at least 2000 distinct values, and a modal
    share of at most 10%
  - the floors and the manifest totals

## Decisions

- **All 1040 samples are emitted for every record.** On every probed row
  `EXP_WORD_LEN` is 1040. The 8-sample pre and post segments join the
  1024-sample record without a jump: the median |delta| is 1 ADU at both
  junctions and 2 ADU inside the record. No record is trimmed and all samples
  have the same length.
- **All X-ray grades are kept** (Hp/Mp/Ms/Lp/Ls). They share the same pulse
  physics and differ only in how close the neighbouring pulses are; Lp/Ls
  records may contain a second pulse. Baseline (BL), lost (EL) and rejected
  records are excluded. In the full build (48,000 records) the grades are
  Hp 43,105 (89.8%), Mp 2,393, Lp 1,977, Ms 322 and Ls 203. No row in the
  scanned range of any observation was rejected.
- Only ADC-sample mode with 1K records is kept. Every probed row (8,000+ rows
  in 5 observations) was mode 0 with RECORD_LEN 1024.
- No baseline subtraction or re-centring: the raw signed codes are emitted.
- One series. All pixels (including calibration pixel 12) are the same
  detector type and ADC chain.

## Scope

60 observations x 800 pulse records = 48,000 samples of 1040 int16 values,
99,840,000 bytes. Records come from the start of each observation (the first
800 keepable rows of a 3 MB prefix), so the bounded prefix is the deliberate
subset of a 19.8 GB source.

## Pre-build similarity check

A Strict v2 `zlsim gate` on 4,000 records from 5 probe prefixes returned
verdict OK. The nearest family was the MSL SAM TLS laser scans
(fdist 0.386), and nothing was flagged as a clone. The production gap was
+14.8%, best_bf 3.11, and the top operation was `zl.delta_int`.

On the full build (48,000 records, 2026-12-21) the Strict v2 `zlsim gate`
returned verdict STRONG. Nothing was redundant and there were no sibling
clones, fill warnings or interleave warnings. Results: own ratio 3.11,
production geomean 3.79, gap +17.3%, top operation `zl.delta_int`, modal
share 0.078. The nearest neighbour was phastCons124way u16 at fdist 0.744
(the threshold is 0.15), followed by the MSL SAM TLS scans at 0.767. The
families the screener named (rodare CeBr3 PMT, IMAP IDEX TOF, DANDI spike
snippets, OSCGrid COMTRADE) are not among the 10 nearest neighbours.
