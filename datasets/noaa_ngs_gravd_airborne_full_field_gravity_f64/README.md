# NOAA NGS GRAV-D airborne full-field gravity (1 Hz BETA blocks), float64

GRAV-D (Gravity for the Redefinition of the American Vertical Datum) is the
NOAA National Geodetic Survey airborne gravimetry programme. Each survey
*block* is released as a zip under `https://geodesy.noaa.gov/pub/grav-d/<BLOCK>/`.
The zip's main member `*_Gravity_Data_BETA<n>.txt` holds NGS's official
full-field airborne gravity product, sampled along survey flight lines. Per the
block ReadMe it has "not had the mean field removed, nor been corrected for
altitude ... not been leveled in any way".

This recipe emits **column 6 (full-field gravity at altitude, mGal)** as raw
little-endian float64, with one sample per contiguous 1 Hz segment of each
survey flight line.

## Scope

- 53 blocks, using the latest release of each (BETA2 where one exists; see
  `sources.tsv`). Coverage: Alaska, the continental US, Puerto Rico and the
  Gulf of Mexico.
- 11 blocks are excluded after probing the data itself, never from the card
  alone:
  - 20 Hz products (50 ms steps, interpolated gravity): AS08, AS09, CS09,
    CS10, ES10 (BETA2), MS05 (BETA2).
  - Mixed-rate blocks: AS06 (lines 101-110 at 1 Hz, 111 onward at 20 Hz),
    ES07 (29 lines at 1 Hz, then 20 Hz lines), MS01 (1 Hz except its last two
    lines, MS01246 and MS02245, at 20 Hz; found at build time), PN03. These are dropped whole
    so that regimes never mix.
  - CS08, which prints real digits below 0.01 mGal (e.g. `975695.518400`) and
    so sits on a different tick lattice.
- Only the main data member is used. Supplements (cross lines and transit
  flights), PDFs, KML files, metadata and the `*_images.zip` files are not used.
- Download size is 198,595,865 bytes (53 zips). The main members hold
  8,015,269 data rows.
- Realized output: 2,285 samples (contiguous 1 Hz segments of at least 1,000
  epochs), 7,946,652 values, 63,573,216 bytes. Median 3,541 values per
  sample, minimum 1,001, maximum 7,895.

## Homogeneity

The quantity, unit (mGal), product level (BETA full-field, unleveled, at
altitude), cadence (1 Hz, enforced row by row) and tick (0.01 mGal, enforced
value by value) are the same in every block. There are two text layouts:

- old: `AN05101 78969 66.341019 -137.674554 5763.039394 980616.410000`. The
  time is seconds-of-day and gravity has 6 decimals whose last 4 are always
  `0000`.
- new: `AS07101 20170617224011000   57.05827795 -153.66633015 7246.374 979497.70`.
  The time is YYYYMMDDhhmmssSSS and gravity has 2 decimals.

Both layouts carry the same quantity and lattice. Four old-layout blocks
(CS03, EN08, EN10, ES03) have an undocumented 7th column that looks like an
anomaly; it is ignored. Survey altitude is mostly about 6 km, with some early
blocks at about 11 km. That only shifts the level by about 3,000 mGal within
the same quantity.

## Width choice (float64)

The product is an 8-significant-digit decimal (for example `980616.41`).
float32 spacing near 980,000 is 0.0625 mGal, so float32 cannot hold the
published value. float64 is the natural parse of the published decimal, the
same reasoning as the accepted ILRS time-of-flight and NOAA CO-OPS decimal
families. The values would also fit int32 as 0.01 mGal codes, but that
integer code is a local re-encoding, not the published representation. The
stored double is the nearest binary64 to the published decimal and
round-trips to it exactly.

## Natural record and missing values

The natural record is one survey flight line (line ID in column 1, such as
`AN05101`), in file order. A segment closes when:

- the line ID changes;
- the time step is not exactly +1 s (a seconds-of-day midnight wrap counts as
  +1 s);
- a duplicate or backward timestamp appears;
- a gravity value is missing or a sentinel (not a plain decimal, or outside
  [960000, 990000] mGal).

There is no interpolation. Segments shorter than 1,000 epochs are dropped.
Most lines are a single segment. A few contain short gaps and become 2-3
segments, named `<line>_s<k>.bin`.

Each pinned block must also pass two regime checks, otherwise the build
fails: no sub-second steps and no digits below 0.01 mGal.

## Files

- `sources.tsv`: the pinned zips. For each one: block, zip name, zip size,
  sha256 (recorded at the first download on 2026-11-30, now pinned and
  enforced), main member name, and the member's CRC32 and
  sizes from the central directory.
- `scripts/gravd.py`: listing check, download validation (the member CRC
  check, the `Access_Constraints: None` check in the shipped FGDC/ISO
  metadata, and a parse of the head rows) and the build.
- `scripts/verify_samples.py`: an independent re-derivation using Decimal and
  datetime. It byte-compares every sample and checks the index, the manifest
  counts, the lattice, the range, non-constancy and the floors.
- `scripts/selftest_gravd.py`: a synthetic self-test, run by `build.sh`.
- `scripts/discover.py`: documents how `sources.tsv` was resolved. It is not
  run by the pipeline.

## License

U.S. Government Public Domain: a NOAA/NGS federal work product under
17 U.S.C. 105. The FGDC/ISO metadata shipped in 52 of the 53 zips states `Access_Constraints: None`
(PS02's ISO XML spells it `Access Constraints: None`). AS07, a new-layout block, ships no
metadata file; it is covered by the same NGS programme-level public-domain status.
The use constraint asks users to read the metadata and acknowledge the
Originator. The data are archived at NCEI under doi:10.25921/cjc9-bh63; the
InPort record is https://www.fisheries.noaa.gov/inport/item/39698.

## Caveats

- BETA products are provisional, which is why sizes, CRCs and sha256 are
  pinned. If a newer BETA appears upstream, `download.sh` warns but stays on
  the pinned release.
- Gravity along a line is smooth (about 0.1 mGal/s). It is still real
  measured material with a distinct structure: a large constant level with
  slow 0.01-mGal-tick variations.
