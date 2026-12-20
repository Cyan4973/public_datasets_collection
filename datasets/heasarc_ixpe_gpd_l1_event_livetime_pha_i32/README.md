# IXPE Level-1 GPD event files (DU1): per-trigger live time since the previous trigger (`LIVETIME`, µs), int32

One sample = the complete `LIVETIME` column of one public IXPE Level-1 event
file for detector unit 1 (`ixpe<seg>_det1_evt1_vNN.fits.gz`, EVENTS
extension). It holds every trigger in table (time) order as native signed
32-bit integers, byte-swapped to little-endian. That is 52 observation
segments from 52 different targets, spanning cycles 01–05 (DATE-OBS 2022-02-15 to
2026-09-12): 28,665,528 values (114,662,112 bytes), 88,862 to 985,892 per
file.

## What the numbers are

IXPE (Imaging X-ray Polarimetry Explorer, NASA SMEX led by MSFC with ASI) has
three identical telescopes, each with a Gas Pixel Detector (GPD) detector
unit (DU). Every trigger of the GPD readout ASIC becomes one row of the
Level-1 EVENTS table. Column 6 is

    TTYPE6 = 'LIVETIME' / Detector live time since previous event
    TFORM6 = '1J'  (big-endian int32), TUNIT6 = 'us'

It is counted on board in integer microseconds. In every probed row it is the
interval to the previous trigger minus the readout dead time (≈1–3 ms): we
checked `LIVETIME[i] <= (TIME[i]-TIME[i-1])·1e6` for 100% of probed rows,
and build/verify enforce it for at least 99% of rows. The header keyword
`LIVETIME` is its sum over good time. Values are on one 1 µs lattice
(gcd 1, uniform residues), range 0 to 2.39·10⁷ µs in the realized output
(per-file maxima 1.28–2.39·10⁷), and carry no fill or sentinel value. Zeros
are rare: 0.002–0.15% of rows per file. The most common value never covers
more than about 0.15% of a file, and each file has 79k–497k distinct values.

**Level 1 is unscreened.** The table holds every trigger: source X-rays,
diffuse and particle background, cosmic-ray tracks, and events later
flagged by STATUS/GTI. That is the native content of the column, and
nothing is filtered.

**One process, rate-dependent scale.** The interval scale follows the total
trigger rate of the observation. Across the 52 realized samples, the per-file
median runs from 15.7 ms (MCG-5-23-16) to 0.79 s (Cen A), and the share of
values above 65535 from 12.5% (Cyg X-2) to 93.8% (Cen A); 41 of 52 files sit
between 30% and 65%. (An author-phase probe of the Crab, not in the pinned
set, gave a median of 9.3 ms and 4% above 65535.) Every
sample is the same quantity: the same detector, unit, clock lattice and
pipeline. Only the Poisson rate parameter differs, so this is not a mix of
tick sizes or units. Bright, faint and blank-sky-like targets are all
included as they occur in the archive. `filtered/<id>/file_stats.json`
records per-file median, range, fraction above 65535 and zero count, so a
consumer can stratify by rate.

**Why only DU1.** DU2 and DU3 record the same sky with identical
detectors. Their LIVETIME streams are statistically identical siblings, so
breadth comes from more observations and targets instead. DUs are never
mixed.

**Why PHA was dropped** (it is named in the candidate id). The card proposed
`PHA` (total track pulse height, `1J`, ADC counts) as a second primary. The
headers declare `TLMIN23 = 1` and `TLMAX23 = 60000`, so PHA is a 16-bit-scale
quantity. Only ~0.03–0.6% of probed values exceed 60000 (cosmic-ray-like
outliers), and some fall below TLMIN. As a 32-bit family it would be hollow,
so it is not emitted. LIVETIME genuinely uses the upper bytes.

## Selection (pinned in `sources.tsv`; `discover.sh` / `discover.log`)

1. List `https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs/<cycle>/` for
   cycles 01..05: 268 observation directories as listed on 2026-12-20.
2. In each `event_l1/`, keep public DU1 files
   `ixpe<seg>_det1_evt1_vNN.fits.gz` (highest version per segment). Encrypted
   proprietary `*.gpg` files and the 2 uncompressed `.fits` files are
   ignored. 12 directories had no public gzip DU1 file.
3. Per directory, take the lowest-numbered segment with a gzip size of
   20–300 MB (156 directories had none). This bounds per-file prefix cost.
   Each file is one natural record (one observation segment).
4. Read the header (range GET of the first 128 KB) and require
   `TELESCOP=IXPE`, `INSTRUME=GPD`, `DETNAM=DU1`, `FILE_LVL=1`,
   `OBS_MODE=OBSERVATION`, `OBS_ID` matching the name, and `LIVETIME` `1J`
   `us` without TZERO/TSCAL/TNULL. No file was rejected here.
5. Keep at most one file per target. A file counts as a repeat when its
   normalised `OBJECT` name matches an earlier one or its `RA_OBJ/DEC_OBJ` is
   within 0.1° of one (41 repeats dropped, e.g. Mrk 501 and 1ES 1959+650
   monitoring). Directories are visited in (cycle, directory) order.
6. Visit the 59 eligible files round-robin over cycles and keep them until an
   estimated prefix budget of 3.15 GB is reached (7 dropped). Result: 52
   files from cycles 01/02/03/04/05 = 12/11/12/10/7, covering blazars, AGN,
   X-ray binaries, pulsars and magnetars, SNRs and diffuse fields.

All pinned files have NAXIS1 = 146 and LIVETIME at byte offset 24, but the
scripts recompute both from the TFORM list. Pinned per file: URL, full gzip
size, ETag, Last-Modified, NAXIS1/NAXIS2, table offset, LIVETIME offset,
EVENTS `CHECKSUM`/`DATASUM` keyword strings, OBJECT, RA/Dec, DATE-OBS, ONTIME.

## Bounded prefix download

Each `.fits.gz` is a single gzip stream: primary header, EVENTS header,
fixed-width table (146 B/row), then the `PIX_PHAS` heap (PCOUNT often
GBs uncompressed), which takes about two thirds of the compressed bytes. The
fixed table therefore sits in a bounded prefix, about 34% of the file on the
RCW 86 probe. `download.sh`:

- checks the upstream Content-Length and ETag against the pins (an upstream
  version change fails loudly instead of mixing bytes);
- fetches byte ranges from offset 0 in 16 MiB chunks, each requiring HTTP 206
  and the exact length, and appends them to a `.part` file. A re-run resumes
  from the `.part` size. `--speed-limit/--speed-time` is used, never
  `--max-time`;
- starts at 0.55 × (uncompressed header+table length) and runs
  `scripts/download_check.py check`. That script decodes the prefix with
  `zlib.decompressobj(31)` (truncated stream, no trailer needed) and either
  accepts it or asks for more bytes, sized from the measured compression
  ratio (+2% and 256 KiB). The prefix is never a fixed blind cut;
- validates the decoded table semantically (headers vs pins, LIVETIME rules
  below) and records the prefix size, row count and SHA-256 of the decoded
  EVENTS table in `downloads/<id>/prefixes.tsv`.

Realized download (2026-12-20): 2,792,047,230 bytes of prefixes, against a
discover estimate of 3,139,773,861 at a conservative 0.75
compressed/uncompressed ratio. The full files total 9.14 GB and are never
fetched.

Integrity caveat: the gzip CRC and the FITS DATASUM cover the whole
file/heap, so they cannot be checked on a prefix. Integrity instead rests on
the pinned ETag/length, a clean deflate decode, the pinned header geometry and
CHECKSUM/DATASUM strings, the semantic checks, and the decoded-table SHA-256.
The SHA-256 values from the first realized download (2026-12-20) are pinned in
the `table_sha256` column of `sources.tsv`, and download, build and verify all
enforce them.

## Missing values and checks (download, build and verify alike)

LIVETIME has no null convention. The following are fatal: negative values,
constant samples, fewer than 100 distinct values, any one value covering at
least 80% of rows, LIVETIME exceeding the TIME interval (+2 µs) for more
than 1% of rows, any header/pin mismatch, and a prefix that does not cover
the table. Nothing is imputed or dropped.

## Scripts

- `discover.sh` / `scripts/discover.py`: documentation tooling (listings,
  HEAD, 128 KB header range reads) that regenerates `sources.tsv`.
- `download.sh` + `scripts/download_check.py`: the bounded prefix fetch
  described above.
- `build.sh`: runs `scripts/selftest.py` first. It builds synthetic IXPE-like
  FITS files with `X` and `Q` columns, a heap, multi-member and truncated
  gzip, and negatives (DU2, TZERO/TSCAL, 1K, NAXIS1 mismatch, negative,
  constant, LIVETIME > Δt, corrupt deflate). Then `scripts/build.py` writes
  `samples/<id>/ixpe_gpd_du1_l1_event_livetime_us_i32/<file stem>.bin`,
  `index/<id>/samples.jsonl` (min/max from stored int32) and
  `filtered/<id>/file_stats.json`.
- `verify.sh`: independent re-decode with the `gzip` module and its own
  FITS card reader and TFORM arithmetic. It compares stored bytes exactly and
  re-checks the index, the stats, floors, duplicates and the manifest counts.

## Rights

NASA SMD data license: "Unless the data file is marked with a restrictive
notice or license, data that is provided from a NASA-led mission including
observations, engineering, calibration, and auxiliary data are licensed as
Creative Commons Zero." The HEASARC policy adds: "HEASARC materials are all
available freely for your use." IXPE is NASA-led (MSFC), the L1 headers
carry no restrictive notice, and only unencrypted public data are used.
