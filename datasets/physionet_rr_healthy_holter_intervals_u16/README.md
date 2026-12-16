# PhysioNet RR interval time series from healthy subjects: Holter RR intervals (uint16)

This recipe collects the complete beat-to-beat RR interval series of the
healthy volunteers (aged 1 month to 55 years) in the PhysioNet project
[RR interval time series from healthy subjects v1.0.0](https://physionet.org/content/rr-interval-healthy-subjects/1.0.0/)
(Irurzun, Garavaglia, Defeo & Thomas Mailland, 2021, DOI
10.13026/51yd-d219). The release has 147 subject files, of which 146 are
distinct (see the `404.txt` duplicate below). Each sample is one subject's
file, stored unchanged as little-endian `uint16` milliseconds.

## Source and license

- Project page: https://physionet.org/content/rr-interval-healthy-subjects/1.0.0/
  (published 2021-08-30). Its 'Access Policy' says: "Anyone can access the
  files, as long as they conform to the terms of the specified license.
  License Creative Commons Attribution 4.0 International Public License".
  The release also ships `LICENSE.txt` (the CC BY 4.0 legal code), which is
  pinned through `SHA256SUMS.txt`. Access is open and needs no credentials.
- Files come from PhysioNet's anonymous S3 mirror
  `https://physionet-open.s3.amazonaws.com/rr-interval-healthy-subjects/1.0.0/`.
  Its `SHA256SUMS.txt` (sha256 `569d6d3e...0e745e`, 11,000 bytes) is
  byte-identical to the one on physionet.org (checked 2026-12-16).
- Citation: Irurzun, I. M., Garavaglia, L., Defeo, M. M., & Thomas Mailland,
  J. (2021). RR interval time series from healthy subjects (version 1.0.0).
  PhysioNet. https://doi.org/10.13026/51yd-d219. Also cite the standard
  PhysioNet reference (Goldberger et al., Circulation 2000).

## What the data are

According to the authors, healthy volunteers were recorded for 24 h with
three-channel Holter recorders: DMS300-7 / DMS300-3A (CardioScan 10/11) and
Galix (Galix software). Both have a 128 Hz write-out sampling rate. The Holter
software detected beats automatically, and two cardiologists then examined
and corrected them. Records were then reviewed beat by beat to correct R peaks.
Series with more than 8% artifacts, or with any artifact longer than 20 s,
were excluded. In the accepted series, artifact segments were removed and the
RR intervals on either side of each gap **simply concatenated**, so
consecutive values are not always contiguous beats. This is the published
form of the data. The recipe keeps it as-is: it inserts no gap marker and
interpolates nothing. The source quotes an RR determination error of about
8 ms.

Each `<ID>.txt` holds one positive integer RR interval in ms per line. Some
files use CRLF line endings and others use LF, and some end with a blank line.
The 147 subject IDs are 000-013, 401-427 and 4000-4120, with gaps. Files are
149,943-907,158 bytes, 92,185,383 bytes in total.

`patient-info.csv` (age and sex) is **not** used. Its ID list disagrees with
the released files in 9 places each way: the files 425, 4023, 4036, 4044,
4057, 4071, 4074, 4078 and 4079 have no row, and the rows 12, 417, 4063, 4073,
4080, 4104, 4105, 4122 and 4123 have no file. A demographic join would
therefore be unreliable, and none is attempted.

**Source quirk in `008.txt`.** The published `008.txt` has sha256
`45cc9e15…cc6a3`, which matches SHA256SUMS.txt. After its last RR value
(`852`), it has a final line containing only `@` (line 98,217). That single
trailing sentinel line is dropped, so the file yields 98,216 RR values. The
build parser (`TRAILING_SENTINELS` in `rr_common.py`) and the verify parser
(`SENTINEL_FILE` in `rr_verify.py`) handle this on their own, and both apply
it only to `008.txt` and only to its final non-empty line. Each requires the
sentinel to be present. Any other non-digit content, in any file or position,
is still fatal. The other 146 files contain only digits, CR and LF.

**Source duplicate `404.txt`.** The release publishes `404.txt` as a
byte-identical copy of `403.txt` (424,209 bytes each). SHA256SUMS.txt lists
both with the same sha256 `ac2c7974…3f400`, so this is how the release is
published, not a download fault. The copy is not a distinct subject series,
so it yields no sample. The build (`SOURCE_DUPLICATES` in `rr_common.py`)
requires its listed digest to equal 403's. Verify (`COPY_FILE` in
`rr_verify.py`) separately requires the two files to be byte-equal and their
listed digests to match. Any other duplicate sample is fatal. A scan for
shared 40-value windows across all 147 files found no other overlapping pair.

## Homogeneity

There is one series, `rr_healthy_holter_interval_ms_u16`. Every subject has
the same quantity (RR interval), unit (ms), integer lattice (1000/128 ms
write-out, rounded to integer ms) and generation process (Holter recording,
corrected beat detection, artifact removal). The source says 71 subjects are
under one year old. Their RR level is roughly 250-600 ms, against roughly
600-1800 ms for adults. That is a level shift within one process, not a
different regime, so all subjects stay in one series. The index records each
sample's `median`, so the level can be seen per sample.

## Conversion

1. `download.sh` fetches `SHA256SUMS.txt` and fails unless its sha256 is the
   pinned value. It then fetches `LICENSE.txt` and every `<ID>.txt` listed
   there, checks each file's sha256, and refetches a file once on mismatch.
   It also fetches the project page as license evidence. Finally
   `scripts/validate_download.py` re-hashes everything, checks the file count
   (147) and the total bytes (92,185,383), strictly parses every file, and
   writes `download_inventory.json`.
2. `build.sh` (`scripts/rr_build.py`) uses local files only. For each subject
   file, in numeric ID order, except the pinned copy `404.txt`, it does the
   following:
   - Re-checks the file's sha256.
   - Requires that only ASCII digits, CR and LF occur (after dropping the
     documented trailing `@` line of `008.txt`).
   - Splits the text on whitespace.
   - Requires every token to match `[1-9][0-9]*` and to be <= 65535. Any
     other token is fatal: nothing is clipped or skipped.
   - Writes the values, in file order, as little-endian `uint16` to
     `samples/<id>/rr_healthy_holter_interval_ms_u16/<ID>.bin`.

   One sample is one subject's complete file. Subjects are never
   concatenated, split, resampled or filtered.
3. `verify.sh` (`scripts/rr_verify.py`) does not import the build code. It
   re-parses each file with a separate line-based parser, decodes every
   sample with `struct '<H'`, and requires the values to match exactly. It
   then re-derives every index field and re-applies the non-degeneracy rules:
   at least 1000 values, at least 32 distinct values, at least 50% non-zero
   beat-to-beat changes, and no duplicate samples. It also checks that there
   are no stray files and that the manifest's `sample_count` and
   `total_size_bytes` match.

## Lattice and value statistics

The build writes disclosure statistics to
`filtered/<id>/ingest_stats.json`, and per-sample fields to the index:
`minimum`, `maximum`, `median`, `distinct_values`, `zero_delta_fraction`,
`delta_entropy_bits`, `value_entropy_bits`, and `lattice_fraction`. The last
is the share of values within 1 ms of a multiple of 7.8125 ms. A self-test on
4 real files (000, 005, 4005, 427; 451,928 values) gave the following:

- range 211-1828 ms, with 153-248 distinct values per file;
- lattice fraction 0.99999 overall;
- distinct-value steps in the 250-2000 ms band: mostly 7 ms and 1 ms (a
  lattice level written as two neighbouring integers, for example 390 and 391
  for 390.625 ms), with a few 6 and 8 ms steps;
- beat-to-beat delta entropy 4.36-6.27 bits per file, with deltas
  concentrated on 0, ±1, ±7, ±8, ±15, ±16 and ±23 ms.

**Full-data figures** (146 samples, 22,494,691 values; from
`ingest_stats.json`):

- Global range 7-1992 ms. There are 528 distinct values globally and 88-360
  per sample (median 200). No value is above 2000 ms. 5,993 values are below
  250 ms, and 226 of those are below 150 ms (minimum 7 ms, in subjects 4028,
  4070 and 4111). Values that low are physiologically implausible: they are
  residual detection artifacts in the published series. They sit on the same
  lattice (7, 8, 15, 16, 23, 31, … ms) and are kept, not clipped.
- Lattice adherence: 99.9995% of all values lie within 1 ms of a multiple of
  7.8125 ms. The worst sample is at 99.998%. Only 90 values are 1.25-2 ms off
  the lattice.
- Steps between neighbouring distinct values in the 250-2000 ms band:
  1 ms ×248, 5 ms ×1, 6 ms ×73, 7 ms ×141, 8 ms ×8. So the written values form
  a 7.8125 ms lattice whose levels are rounded to one or two neighbouring
  integers. The source's "7/8 ms lattice" description holds, with 6 ms gaps
  where one level is written as two integers.
- Beat-to-beat deltas: global delta entropy 5.17 bits, and 2.93-7.34 bits per
  sample (median 4.99). The most common deltas are 0 (12.2%), ±8, ±1, ±7, ±16,
  ±15, ±9 and ±23 ms. The global value entropy is 6.63 bits.
- Level: 111 samples have a median RR below 600 ms (infants and young
  children) and 35 have a median of 600 ms or more.
- Values per sample: 35,925-226,787 (median 166,104).

## Realized scope

146 samples, one per distinct subject file (147 published, minus the
byte-identical `404.txt`). 22,494,691 values, 44,989,382 primary bytes. Both
are pinned in `rr_common.py` and `manifest.toml`.

## Caveats

- Holter RR series are not raw sensor samples. They come from cardiologist
  review and artifact removal, and contain the source's documented
  concatenation across removed segments.
- These are de-identified human health data, published open access under CC
  BY 4.0 by the original authors. No demographic field is emitted.
- The nearest local families are `physionet_ctu_uhb_ctg_fhr_u16` (fetal heart
  *rate* at 4 Hz, bpm x 100 codes on a 25-code lattice) and other slowly
  varying u16 integer series. This series is per-beat intervals on a
  7.8125 ms lattice. Values were not altered to increase their distance from
  those families.
