# google_fonts_ofl_gvar_glyph_deltas_i16

Signed int16 glyph-outline variation deltas decoded from the OpenType `gvar`
table of the Google Fonts SIL-OFL-1.1 variable fonts, in two single-component
primary series:

- `gvar_point_deltas_x_i16`: the X (horizontal) deltas
- `gvar_point_deltas_y_i16`: the Y (vertical) deltas

One upright variable font file = one sample in each series. Both series cover
the same 347 fonts.

## Source

- Repository `github.com/google/fonts`, commit
  `214da10a99e5a6d390cb7465c4bd217f4d3f41ce` (main on 2026-12-16).
- `scripts/fonts.tsv` pins 399 fonts (path, size, git blob SHA-1, unitsPerEm,
  family `OFL.txt` blob SHA-1), 152,702,560 font bytes plus ~1.8 MB of license
  texts. `scripts/discover.py` documents how the list was resolved: a blobless
  shallow clone for the tree (the anonymous GitHub REST API was rate-limited)
  and two HTTP range requests per font to read the `head` table.
- Selection: `ofl/<family>/<Name>[<axes>].ttf`, upright only (one per
  family; Italic twins are excluded consistently), no `Playwrite*` families,
  TrueType outlines with `gvar`, `unitsPerEm == 1000` (UPM rescales delta
  magnitudes, so 2000/2048/... fonts would be a different scale regime), file
  size <= 4,000,000 bytes. The size cut removes 20 pan-CJK and large
  multi-script files (Chiron*, Noto SC/TC/HK/JP/KR, M PLUS, 42dot/Asta Sans,
  Google Sans, Datatype; ~330 MB) that share most ideograph designs and would
  dominate the byte budget.
- License: SIL Open Font License 1.1, with each family's `OFL.txt` downloaded
  and checked.

## Quantity and conversion

Each component file holds the exact int16 values the packed runs encode
(zero, int8 and int16 runs) for one component, in this order: glyph id
ascending (glyphs with variation data only), then each tuple variation in
stored order (shared-peak, embedded-peak and intermediate-region tuples alike),
then the explicitly stored points of that tuple in stored order. The X file has
only the X deltas and the Y file only the Y deltas. For each font both files
have the same length, and element i of X and element i of Y belong to the same
(glyph, tuple, point).

- Why two series: gvar serializes each tuple as an X block followed by a Y
  block of the same length. Tuple blocks are short (the per-font median is 7
  points; there are 1,053,421 blocks), so a combined stream would switch
  between two differently distributed components every few values. The
  recipe follows the one-component-per-file rule and splits them.
  `verify.sh` re-interleaves X and Y per tuple and checks the result against
  the SHA-256 of the earlier combined stream for every font
  (`scripts/combined_stream_sha256.tsv`). This shows the split loses nothing.

- Point count per glyph: simple glyph points or composite component count,
  plus 4 phantom points. Packed point numbers with count 0 mean all points.
- Sparse tuples: only stored deltas are emitted, in stored point order; no IUP
  interpolation of unreferenced points.
- Strict parsing: every tuple's serialized data must be consumed exactly, point
  numbers must lie below the point count, 32-bit delta runs are rejected, and
  only zero padding (<= 3 bytes) is allowed after a glyph's data. A font that
  fails is dropped and logged, never padded.
- Near-duplicate filter (per font, applied to both components): per-glyph
  fingerprints of the non-phantom (X, Y) deltas; processing fonts in path
  order, a font is dropped when >= 50% of its delta
  weight already occurs in earlier kept fonts (Lexend spacing variants,
  Baskervville/BaskervvilleSC, Cairo/CairoPlay, Alumni Sans SC, Stack Sans
  twins in local tests). Distinct designs (Red Hat Display vs Text, Sofia Sans
  widths) overlap by < 1%.

## Width honesty

int16 is the format's native delta type. Most deltas fit in int8 (the encoder
packs them as bytes where possible), but some do not. Full build: 347 fonts
kept of 399 pinned. The 52 drops are all near-duplicates; no font failed
strict parsing. Total output is 694 files and 128,685,448 bytes.

| series | files | values | bytes | range | zeros | outside int8 |
|---|---|---|---|---|---|---|
| `gvar_point_deltas_x_i16` | 347 | 32,171,362 | 64,342,724 | -2006..3000 | 20.72% | 3.29% |
| `gvar_point_deltas_y_i16` | 347 | 32,171,362 | 64,342,724 | -1594..2970 | 33.65% | 0.57% |

Per-font, per-component value counts range from 3,446 to 2,530,284 (median
35,222). X is the wider and denser component: weight and width axes move
stems and advance widths sideways. Y has more zeros and is rarely beyond
int8. `ingest_stats.json` records per-series totals, per-font per-component
statistics, and every drop reason.

Composition notes: 75 kept fonts are Noto script fonts, holding 32% of the
values. The largest fonts are listed below with their values per component.

- Roboto Serif: 2.53M, 4 axes
- Geist Pixel: 1.48M, but low-entropy: a pixel font with one ELSH axis.
  X has 21 distinct values in -16..16 and Y has 19 in -22..5.
- Climate Crisis: 1.24M, YEAR axis
- M PLUS 1 Code and Hahmlet

## Scripts

- `download.sh`: curl, resumable (`-C -`, stall-based limits); then
  `gvar_deltas.py check-downloads` validates size, git blob SHA-1, sfnt
  structure, unitsPerEm 1000, the presence of `fvar`, and the OFL 1.1 text.
  Invalid files are deleted so a re-run refetches them. It also writes
  `SHA256SUMS`.
- `build.sh`: synthetic self-test, then re-validation, decoding, and the
  index and `filtered/.../ingest_stats.json`.
- `verify.sh` runs the self-test, then:
  - re-decodes every font and re-derives every keep/drop decision
  - compares both component files byte for byte and by SHA-256
  - asserts len(X) == len(Y) for each font
  - checks the lossless re-interleave
  - checks min/max and runs the degeneracy check on each component file
    (at least 1,000 values, at least 3 distinct, not all zero)
  - matches the stats, the per-series manifest totals, and the 1 GB cap

The self-test encodes synthetic gvar tables with zero, byte and word runs, runs
longer than 64, shared, private and all-point lists, word point runs, 2-byte
point counts, embedded and intermediate tuples, and composite and empty glyphs.
It decodes them back exactly and checks that a corrupted tuple size is
detected.
