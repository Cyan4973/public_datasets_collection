# NIST AMMT Overhang Part X16: commanded galvo laser-spot X/Y positions (int32 nm)

The build command streams ("XYPT files") of the 250-layer laser powder-bed-fusion
build "Overhang Part X16" on the NIST Additive Manufacturing Metrology Testbed
(AMMT): 16 nominally identical IN625 overhang parts, built 3 July 2019. Each
layer file lists, every 10 µs, the laser-spot position commanded to the
galvanometer scanner (X and Y, in mm with exactly 6 decimals), the laser power
P (0/100/195 W) and the camera trigger T (0/2). This recipe keeps the X and Y
columns as exact integer nanometres in int32, one sample per layer per axis.

- Source: NIST Public Data Repository record mds2-2309, version 1.1.1,
  <https://data.nist.gov/od/id/mds2-2309> (DOI 10.18434/mds2-2309).
- License: NIST open license, <https://www.nist.gov/open/license>. The RMM
  record declares this license and `accessLevel = public`, and `download.sh`
  re-checks both. Works of NIST employees are not subject to US copyright
  (17 U.S.C. 105), and the license grants foreign rights to print, publish,
  prepare derivative works and distribute. The accepted recipe
  `nist_ammt_overhang_x16_meltpool_camera_u8` uses a different file set
  (MPM camera TIFFs) from the same record under the same grant.
- Format reference: user notes section 4.3 ("the XYPT command files ... represent
  the commanded laser scan pattern for each layer"), and Lane & Yeung (2020)
  J. Res. NIST 125:125027 for the X4 sibling build (same XYPT format; each row
  is a 10 µs interval).

These are **commanded** positions written by the scan-path generator, not
measured galvo feedback. The recipe does not touch the DAQ files, which hold
the ADC-sampled galvo feedback and are a different quantity.

## Source layout and what is fetched

There are ten zips `XYPT_L001-025.zip` .. `XYPT_L226-250.zip` (152-174 MB each,
1.62 GB in total). They hold 250 raw-deflate members `XYPT_L0001.csv` ..
`XYPT_L0250.csv`, which inflate to 50-85 MB of text and 1.1-1.9 M rows each.
Lines look like `-49.310000, 16.810000, 195.000000, 0.000000\r\n`.

`download.sh` never fetches a whole zip. It fetches:

1. the RMM record (license, access level, and zip sizes and sha256 equal to
   `members.tsv`), the user notes PDF (sha256-pinned), and the ten published
   `XYPT_*.zip.sha256` files (must equal the pinned sha256);
2. the last 64 KiB of each zip, whose central directory must reproduce
   `members.tsv` exactly (offset, sizes and CRC-32 of all 250 members);
3. for each of the 50 selected layers, the bytes from the local header to the
   end of the compressed data. The member is trimmed, fully inflated, and
   checked against the central-directory size and CRC-32. The first and last
   1,000 lines must match the format.

The download is about 325 MB (323,208,917 compressed member bytes, plus the
tails, notes and record). `discover.sh` re-derives `members.tsv` from the
record and the zip tails.

## Selection

- **Deduplicate by CRC-32.** Five layer files are byte-identical to an earlier
  layer (20=8, 22=10, 24=12, 25=13, 26=14) and are dropped, leaving 245 unique
  layers.
- **Take 50 evenly spaced layers**:
  `index_i = (2*i*(N-1) + (K-1)) // (2*(K-1))`, N=245, K=50. The result is
  layers 1, 6, 11, 16, 23, 31, ..., 245, 250: 25 odd and 25 even layers, with
  every residue of the 12-layer duplicate cycle hit 3-5 times. The scan
  pattern alternates by parity (see below) and repeats with the cycle, so an
  even spread avoids a contiguous block of near-identical layers.

Every row of a selected layer is kept, including the short block of all-zero
rows before the first move. Layers are not trimmed, tiled or resampled: one
layer (about 1.1-1.9 M values) is the natural record.

## Conversion

Each X/Y token has the form `-?DIGITS.DDDDDD` (mm), and every token in the
stream has exactly 6 fraction digits. The value in nanometres is therefore the
integer `sign * (int(DIGITS)*1_000_000 + int(DDDDDD))`, computed without
floats. `-0.000000` becomes 0. Values are written in source row order as
little-endian int32.

- `build.py` validates each block of complete lines with a full-match regex
  (all four tokens, `", "` separators, CRLF). It extracts the tokens, removes
  `.`, and parses the result with `int()`.
- `verify.py` imports neither build module. It inflates each member in one
  shot (CRC-32 and size check), splits on `", "`, checks each token with
  partition and digit/length tests, recomputes both columns, and requires
  byte-identical sample files, the exact sample set, index fields (including
  min/max from the stored int32 and sha256), distinct samples, and the
  manifest totals.
- `selftest.py` runs at the start of build and verify. It builds synthetic
  deflate members (real local header) and checks exact values in both parsers,
  including `-0.000000`, leading zeros, and the int32 limits ±2147.483647 mm.
  It requires 13 malformed variants to be rejected: 5/7 decimals, `+`, `_`,
  an exponent, a space, a missing separator space, a missing field, int32
  overflow on both sides, an empty integer part, LF only, and a missing
  terminator. It also requires 4 tamper cases to be caught (CRC, truncation,
  member name, corrupted payload).

During authoring, both parsers gave identical X and Y columns on the real
member `XYPT_L0004.csv` (1,494,403 rows).

## Signal character (from probes of real layers)

- X spans about -49,310,000..48,310,000 nm and Y about
  -16,810,000..16,810,000 nm, both far beyond int16.
- Odd layers hatch along Y: dY = ±8000 nm per step (0.8 m/s) on about 58% of
  rows, while dX = 0 on about 75%. Even layers hatch along X (the same
  ±8000 nm steps in X) with Y holding on about 84% of rows. Slower segments run at
  ±2000 nm/step (probably contours), and there are acceleration ramps (for example 864, 917 or
  1756 nm steps) and jumps between vectors.
- In layer 4: 1.49 M rows, 204k distinct X values and 60k distinct Y values.

Because the hatch axis alternates by parity, the X and Y series each mix both
regimes. A sample is one layer of one axis, so the two series are separate
homogeneous streams, not interleaved tuples. The two axes are not mirror
images: their extents differ (about 98 mm in X, 34 mm in Y), as do the
contour/jump structure and the step distribution. In the build-phase
Strict v2 run, `sibling_clones` came back empty, so both axes stay. If a later
re-check flags them as clones, the repair is to keep X only.

## Homogeneity

One machine (NIST AMMT), one build, one controller output format, one unit
(nm), one 10 µs time base and fixed scan parameters for every layer. The
recipe excludes P and T (low-cardinality control codes), the DAQ galvo
feedback, the camera data, and the X4 dataset (mds2-2233).

## Breadth notes (descriptive)

- measurement_type: `laser_scan_command_trajectory`
- instrument_line: NIST AMMT laser powder-bed-fusion galvo scanner, commanded
  XYPT stream at 100 kHz
- archive_collection: NIST Public Data Repository, mds2-2309
- novelty: the local corpus has no machine-tool or scanner command
  trajectory. The nearest families are fixed-point point-cloud coordinates
  (LAS), mocap marker positions and robot controller telemetry (measured
  states).
- measured (zlsim/Strict v2, build phase): verdict STRONG, no redundant series,
  no sibling clones. Nearest feature distance: 0.81 for X (worldclim_tavg)
  and 0.96 for Y (gwa wind speed), against a clone threshold of 0.15. Best
  brute-force ratio is about 531x (X) and 533x (Y), with top op `zl.delta_int`.
  The production-profile geomean is 50x (X) and 72x (Y), a gap of -91% / -85%.
  These streams are very compressible: they are piecewise constant-delta ramps
  and holds.

## Realized scope

50 layers x 2 axes = 100 samples, 77,349,498 values per axis (1.15-1.95 M per
layer, median about 1.6 M), 309,397,992 bytes per series, 618,795,984 bytes in
total. Every selected layer spans X -49,310,000..48,310,000 nm and Y
-16,810,000..16,810,000 nm. Per layer, the hold axis repeats its previous
value on 74-84% of rows and the hatch axis on 6-17%.

## Files

- `members.tsv`: all 250 pinned members (zip name, size and sha256;
  local-header offset; sizes; CRC-32; method).
- `discover.sh`: re-derives `members.tsv` (`--write` to replace).
- `download.sh`: record, notes, sha256 files, zip tails, the 50 members and
  their JSON sidecars.
- `build.sh` / `scripts/build.py`: write the samples, `samples.jsonl` and
  `filtered/<id>/build_stats.json` (per-layer ranges, repeat fractions, P/T
  tallies).
- `verify.sh` / `scripts/verify.py`: re-check the zip tails, then run the
  independent re-derivation.
- `scripts/xypt_member.py`: selection rule, local-header checks and streaming
  inflate with CRC-32.
- `scripts/zipdir.py`: EOCD and central-directory parser.
- `scripts/selftest.py`: synthetic parser and tamper tests.
