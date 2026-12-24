# anssi_ascadv2_stm32f303_raw_power_traces_i8

Raw int8 power-consumption side-channel oscilloscope acquisitions from ANSSI's
ASCADv2 campaign. The device is an STM32F303RCT7 (ARM Cortex-M4) running
ANSSI's affine-masked, shuffled AES-128 (SecAESSTM32). Each sample is one
complete 1,000,000-point acquisition, row *r* of the HDF5 dataset `/traces`
(100,000 × 1,000,000, signed 8-bit) in one of the eight raw files
`ascadv2-stm32-conso-raw-traces{1..8}.h5`.

## Source and license

- Portal: data.gouv.fr dataset `ascadv2` (id `5f86e69087bfce2a36bef1c4`),
  published by ANSSI. The API record declares `"license": "fr-lo"` (Licence
  Ouverte / Open Licence, Etalab, attribution only) and lists the eight raw
  `.h5` resources. `download.sh` re-checks the slug, title, publisher, license,
  the eight URLs, and the description text naming the device and the zeroed
  last traces on every run.
- Files: `https://anssi.s3.sbg.io.cloud.ovh.net/ascadv2/ascadv2-stm32-conso-raw-traces{i}.h5`,
  each 100,008,602,048 B, with `Accept-Ranges: bytes` and last-modified 2026-09-17.
  The API gives no checksum, so each object's ETag is pinned. Every ranged
  response must carry the pinned ETag.
- Citation: Masure & Strullu, IACR ePrint 2021/592. The implementation is at
  github.com/ANSSI-FR/SecAESSTM32.

## Acquisition path (byte ranges only; the files total 800 GB)

For each of the 8 files:

1. Liveness: a one-byte range GET with `-L`. It must return HTTP 206, exact
   `Content-Range: bytes 0-0/100008602048`, and the pinned ETag.
2. Header: a range GET of bytes 0–2047, checked against a pinned sha256. The
   pure-stdlib parser in `scripts/ascadv2_traces.py` reads superblock v0 (8-byte
   offsets, EOF = Content-Length), then the root group symbol table (links
   `info`, `metadata`, `traces`), then the `/traces` v1 object header. It
   asserts:
   - dims [100000, 1000000]
   - fixed-point class, size 1, signed, little-endian, precision 8
   - v3 **contiguous** layout
   - **no** filter-pipeline message
   - `address + 1e11 == Content-Length`
   The data address comes from each header. All eight probed at 8,602,048, but
   only traces1 is asserted against that value.
3. Row block: bytes `[address + 40000e6, address + 40025e6)`, i.e. rows
   40000–40024, 25,000,000 B. It is fetched as 5 MB sub-ranges appended to a
   `.part` file, so a re-run resumes. Each sub-range must be a 206 with the
   exact Content-Range and the pinned ETag. `--max-filesize` refuses a
   full-body 200 (curl exit 63 is fatal, and the check was confirmed against
   the server). Stall detection uses `--speed-limit 1024 --speed-time 120`.
   There is no hard `--max-time`.
4. Each block is validated: 25 complete traces, none all-zero, constant,
   degenerate or saturated, and no duplicates. Its sha256 goes into
   `range_receipt.tsv` together with the URL, ETag, Content-Length, header
   sha256 and address. The eight block sha256 values from the first driver
   download (2026-12-23) are pinned in `BLOCK_SHA256`; download, build and
   verify all reject a block that differs.

Row 99999 of every raw file is documented by ANSSI as zeroed, so it is never
fetched. Expected download: 8 × (25,000,000 + 2,048) B plus the API JSON,
about 200.05 MB.

## Output

- One primary series, `ascadv2_stm32f303_raw_trace_i8`: 200 samples ×
  1,000,000 int8 values = 200,000,000 B. Files are named
  `traces<i>_row<r>.bin` and ordered by file, then row.
- Index: `index/<id>/samples.jsonl`. Besides the required fields, each row
  records the per-trace min/max (computed from the stored int8), distinct
  count, mean/std, order-0 entropy, the fraction of values at -128/127,
  sha256, source file, row and byte offset.
- Stats: `filtered/<id>/ingest_stats.json`. It holds the parsed headers, block
  sha256 values, the aggregate sha256, per-trace ranges, and the
  adjacent-trace mean absolute difference (stride 8).
- Not emitted: `/metadata` (plaintext, key, masks) and `/info` (empty). Neither
  states a scope model or sample rate, so the instrument is described only as
  a digital oscilloscope.

## Homogeneity and selection

There is one device, one firmware and one acquisition campaign. The eight
files are consecutive 100k-trace slices of the same 800k-trace capture, with
identical layout. A pinned contiguous block of 25 rows from every file spreads
the selection across the campaign without mixing regimes. Probe statistics
from rows 40000–40001 of each file:

- per-trace mean 28.3–36.0, sd 25.1–25.5
- 233–244 distinct codes
- order-0 entropy about 6.56 bits
- at most 11 samples per million at -128
- lag-1 autocorrelation about 0.70, with a strong ~7-sample periodicity

## Novelty

The nearest local family is `ascad_atmega8515_raw_power_traces_i8` (ASCAD v1).
It differs on every axis: device (8-bit AVR ATMega8515), channel
(electromagnetic), trace length (100k points), code range (about -71..58,
115–122 distinct codes) and data record. An early Strict v2 gate was run on 16
probe traces (2 per file), placed in a scratch directory outside `.data`. The
verdict was **OK**. The nearest family was `megascenes_colmap_sift_descriptors_u8`
at fdist 0.384, ASCAD v1 was not among the nearest neighbours, and the
production gap was −7.4%.
On the realized 200-trace output (build phase), `strict_v2.py gate` again gave
**OK**: own ratio 1.385 (top op delta_int), production gap −5.9%, and the
nearest family `megascenes_colmap_sift_descriptors_u8` at fdist 0.383 /
d_bf 0.116. ASCAD v1 is not among the 10 nearest neighbours.

## Caveats

- These are synchronized captures of the same AES, so traces resemble each
  other at the same time index. They are still independent acquisitions, with
  a random plaintext and masks for each.
- The record states neither the scope model nor the sample rate.
