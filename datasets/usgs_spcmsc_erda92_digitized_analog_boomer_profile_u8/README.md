# USGS SPCMSC Erda 92-2/92-4 digitized analog boomer profiles (scan grey level, uint8)

Scanned analog paper-chart records of a Huntec boomer high-resolution
seismic-reflection system, collected aboard R/V Erda in Mississippi Sound in
June (cruise 92-2) and August (cruise 92-4) 1992. The USGS St. Petersburg
Coastal and Marine Science Center scanned the paper rolls in 2018 for the
National Geological and Geophysical Data Preservation Program, corrected the
scan skew, cropped blank margins, and exported each survey line to SEG-Y rev 0
with Chesapeake Technology Image to SEG-Y V2.2.

- Release: Bosse, Flocks and Forde (2018), doi:10.5066/F7RV0N0X
  (https://coastal.er.usgs.gov/data-release/doi-F7RV0N0X/)
- License: U.S. Government public domain. The FGDC metadata
  (`Erda92_metadata.txt`, pinned by SHA-256 and re-checked by `download.sh`)
  says: "Access_Constraints: None. These data are held in the public domain.
  Use_Constraints: Public domain data from the U.S. Government are freely
  redistributable with proper metadata and source attribution."

## What one sample is

One complete survey line, which is one `.seg` member of the release archives.
Values are stored trace-major as a raw `uint8` array of shape `[traces, ns]`:

- a trace is one scanned pixel column, i.e. one position along the ship track
- a sample is one pixel row, i.e. one two-way-travel-time bin. The rows run
  from the 0 ms water-surface line down to the record length. The SEG-Y `dt`
  is record length / pixel rows: 30-31 us in 92-2 and 61 us in 92-4. With
  similar row counts, this implies the 92-4 charts cover about twice the
  record length.
- the value is the 8-bit scan grey level: 0 = blank paper, 255 = saturated
  ink. It renders sub-bottom reflection strength as the 1992 chart recorder
  printed it.

Lines hold 5,522-27,756 traces of 3,607-3,642 samples, so each sample is
20-101 MB. `shape`, `segy_dt_us`, source member, CRC32 and statistics are
recorded per sample in `samples.jsonl`.

## Conversion (exact narrowing)

Image to SEG-Y writes every pixel as a big-endian int16 sample equal to
`pixel * 128` (binary-header format code 3). The build:

1. inflates the member, checks CRC32 and size against the central directory
2. checks the SEG-Y headers. The EBCDIC text header must name Chesapeake Image
   to SEG-Y. Format code must be 3, the extended-textual-header count (bytes
   3505-3506) 0, the fixed-length flag and revision 0, and `ns` (bytes
   3221-3222) and `dt` must equal the pins. File size must be
   `3600 + traces * (240 + 2 * ns)`.
3. for every trace, drops the 240-byte trace header and emits `v >> 7` for each
   sample. It fails if any sample is negative or not a multiple of 128 (high
   byte must be <= 0x7F, low byte 0x00 or 0x80), so the narrowing is lossless.
   All 256 grey levels occur.

`verify.sh` re-derives this independently in the inverse direction: widening
each stored byte back to `p * 128` must reproduce the source trace bytes bit for
bit. It also re-decodes four traces per line with `struct.unpack`.

No header or trace-header field (navigation, shot number, time) is emitted.

## The zero value (fill warning)

In the realized build, zero makes up 82.0-92.3% of values on 12 of the 13
lines and 57.5% on the noisier 92-2 line `6f`. This is blank chart paper. The scans were
saved as adaptive black-and-white TIFF and then converted to 8-bit grayscale,
so ink-free paper maps to 0 in the SEG-Y. The zeros are the white space of the
record between and below the reflectors, for example the water column above the
seafloor and the area below acoustic penetration. They are not padding or a
fill sentinel, and they are kept as they are. The judge's fill warning (one
value >= 80%) is therefore expected. The material is a sparse, run-heavy
intensity image: the scout's probe gave H0 about 0.7-2.0 bits and xz about
7-16x.

## Homogeneity and regime guard

The data come from one release, one vessel, one source (Huntec boomer), one
year, one scanner and one Image to SEG-Y V2.2 chain, and form one series. Other
SPCMSC digitized-analog releases are deliberately not mixed in. The Erda 91-3
release (doi:10.5066/F7BV7DRT) keeps the scanned paper texture (mode about 37,
H0 about 5.9 bits) and is a different compression regime. Build and verify
check that every line is in the background-removed regime (mode 0, zero share
>= 0.40, >= 64 distinct levels) and fail otherwise. All 13 selected lines
pass this check on the full build: mode 0, zero share 57.5-92.3%, all 256
levels present, format 3, every value a multiple of 128.

## Selection

There are 99 `.seg` members: 70 in `Erda_SEGY_92-2.zip` and 29 in
`Erda_SEGY_92-4.zip`. Sorted by member name, the recipe keeps index
`floor((i + 0.5) * 99 / 13)` for `i = 0..12`:

- 92-2: lines 10d, 14a, 17b, 1a, 3b, 5b, 6f, 9a, 9h
- 92-4: lines 10b, 15a, 2, 8

N = 13 is the largest even spacing that stays under the 1 GB primary cap
(919,939,839 bytes; N = 14 would be about 1.03 GB). Smaller lines were not
preferred to raise the count. `download.sh` re-derives the selection from both
central directories on every run and fails on any drift from `sources.tsv`,
which pins offsets, sizes, CRC32, `dt`, `ns` and trace counts.

## Download

`download.sh` never fetches the whole archives (1.36 GB and 246 MB). It
fetches:

- the pinned FGDC metadata (32,557 bytes)
- the last 16 KiB of each archive. The `Content-Range` total and the
  central-directory SHA-256 must match the pins.
- the exact `[local header, next local header)` byte range of each selected
  member, with a resumable chunked range loop that uses stall detection
  (`--speed-limit/--speed-time`) and no `--max-time`

That is about 200.3 MB in total. Members are kept compressed. Each one is
validated with a streaming inflate: name, method, flags, sizes, CRC32, a
DEFLATE stream that ends exactly at the range end, SEG-Y headers and trace
count. `build.sh` inflates them again as a stream.

## Breadth probe (pre-recipe)

Three complete lines (92-4 lines 11 and 15b, 92-2 line 2c; not part of the
selection) were run through `tools/autocollect/zlsim.py gate` (Strict v2) as a
throwaway recipe:

- verdict OK, not redundant
- nearest family `noaa_nexrad_level3_radials_u8`: fdist 0.30, d_bf 0.33,
  c_top3 0.51
- next nearest: Cassini radar sigma0, PIV particle images and MODIS snow
  cover, all at fdist >= 0.40
- best_bf about 13.0 (top op `zl.sparse_num`), production gap +0.9%
- fill warning fired (mode share 0.95)

## Files

- `sources.tsv`: pinned selection (archive, member, ZIP range, sizes, CRC32,
  SEG-Y dt/ns/traces, output bytes)
- `scripts/erda_segy.py`: ZIP/SEG-Y helper (metadata, tail, derive, member
  checks, build, synthetic self-test)
- `scripts/verify_samples.py`: independent verification
