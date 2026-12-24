# Google Fonts static TTF hdmx hinted device advance widths (uint8)

Native uint8 hinted device advance widths from the TrueType `hdmx`
(Horizontal Device Metrics) table of the static OFL / Apache-2.0 Google Fonts
TTFs that carry one at google/fonts commit
`ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9`: 92 of the 108 hdmx-bearing fonts
are kept after the licence, degenerate and near-duplicate exclusions listed
under Scope. One sample per font file.

## What the values are

`hdmx` stores, for a set of pixels-per-em (ppem) sizes chosen by the font
build tools, the advance width in whole device pixels of every glyph as
produced by the TrueType hinted rasterizer. It is roughly
`round(advanceWidth * ppem / unitsPerEm)`, adjusted by each glyph's hinting
instructions. Layout engines read it instead of running the hinting
instructions to get advances. Layout (big-endian):

```
uint16 version (0) | int16 numRecords | uint32 sizeDeviceRecord
numRecords x { uint8 pixelSize | uint8 maxWidth | uint8 widths[maxp.numGlyphs] | pad to 4 }
```

Series `hdmx_device_advance_width_u8` (primary) holds `widths[]` only, record-major:
records in stored order (strictly ascending pixelSize), then glyph id.
The `pixelSize`/`maxWidth` header bytes and the padding are dropped. The
values are the exact stored bytes.

## Scope (complete population at the commit)

- 3,116 static `*.ttf` under `ofl/` and `apache/` (no `[` in the path) were
  probed with one HTTP range request each (table directory). `ufl/` (Ubuntu
  Font Licence) is excluded to keep licences to OFL/Apache. The 3 apache
  families used by `google_fonts_glyf_coordinates_i16` (aclonica,
  specialelite, robotoslab) are excluded.
- 108 carry `hdmx`. 6 `apache/jsmath*` fonts are rejected because their
  family directories ship no licence file (`scripts/rejected.tsv`). The
  other 102 all passed the strict parse and are pinned in `scripts/fonts.tsv`
  (22.4 MB of font files).
- Build drops, logged in `ingest_stats.json`:
  - the 4 monospaced AnonymousPro styles (identical tables, 4 ppem sizes,
    3 distinct values: degenerate);
  - 6 near-duplicates (aligned column match vs the kept font in brackets):
    B612Mono-Regular (0.74), -Italic (0.83) and -BoldItalic (0.85), all vs
    B612Mono-Bold; CarroisGothicSC-Regular (0.74 vs CarroisGothic-Regular);
    MiltonianTattoo (0.99 vs Miltonian); PalanquinDark-Regular (1.00 vs
    Palanquin-Bold).
- Result: 92 samples from 56 families, 1,384,102 uint8 values. Per font:
  median 9,382.5 values, min 4,032, max 76,659 (Jomolhari, 3,333 glyphs × 23
  sizes). The pooled stream has 230 distinct values, H0 about 5.6 bits, zlib
  about 1.95x, 1.7% zeros.

Near-duplicate rule: a font is dropped when an earlier kept font has the same
ppem list and ≥ 50% of its glyph columns (the widths of one glyph at every
ppem) match that font's columns in order (difflib matching blocks, so a
glyph inserted or removed does not break alignment). The threshold sits in a
wide gap: among all kept font pairs the aligned column match is at most 0.24,
while the weakest dropped near-duplicate scores 0.74 (B612Mono-Regular, 94% of
bytes identical to B612Mono-Bold; CarroisGothicSC, 80.5% identical to
CarroisGothic), so any threshold from about 0.3 to 0.7 gives the same result. Columns are not matched
across the whole corpus, because a glyph with a common advance (e.g. 500/1000
em) gives the same column in unrelated fonts.

## Strict parse (any failure is fatal)

`version == 0`; `numRecords > 0`; `sizeDeviceRecord == pad4(numGlyphs + 2)`;
table length `== 8 + numRecords * sizeDeviceRecord` (fewer than 4 zero
trailing bytes tolerated); pixelSize strictly ascending; `max(widths) == maxWidth`
for every record. Non-zero padding bytes are only counted. The pinned
hdmx offset, length, directory checksum and SHA-256 per font are in
`scripts/fonts.tsv`.

## Files

- `download.sh`: curl each pinned font plus its family licence file from
  `raw.githubusercontent.com/google/fonts/<commit>/` (resumable), then
  `hdmx.py check-downloads`. That step checks size, git blob SHA-1, the sfnt
  directory, the strict hdmx parse, the pinned hdmx pins, the licence blob
  SHA-1 and the licence text, then writes `SHA256SUMS`. It deletes invalid files.
- `build.sh`: selftest, check-downloads, then build the samples, the index and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: selftest, check-downloads, then an independent re-derivation
  of every keep/drop decision and every sample byte. It also checks the index,
  the stats and the manifest totals, and rejects degenerate samples.
- `scripts/hdmx.py`: the parser and all subcommands (pure stdlib).
- `scripts/discover.py`: how `fonts.tsv` and `rejected.tsv` were resolved.
  It documents the run and is not executed by the recipe.

## Licence

Of the 92 kept fonts: OFL-1.1 (87 fonts, 52 families; 97 fonts / 55 families
pinned), SIL OFL-1.0 (1 font: ofl/jomolhari, whose
OFL.txt is the 22 November 2005 version 1.0 text, which likewise permits use,
modification and redistribution with the licence and copyright notice) and
Apache-2.0 (4 fonts: justanotherhand, rocksalt, syncopate). Each family's
licence text is downloaded next to the fonts and checked against its pinned
kind (`license_kind` in `scripts/fonts.tsv`). Keep the licence texts with any redistribution of the
samples.

## Notes for reviewers

- hdmx is a stored, machine-facing table that rasterizer and layout code
  consume directly. It is not computed here. Its values include hinting
  deviations from the linear scaling of `hmtx` advances.
- The population is small (the whole commit holds only 108 hdmx tables)
  because modern font builds rarely emit hdmx. Every eligible table is collected.
- 89 values in Jomolhari equal 255. They belong to 12 glyphs whose `hmtx`
  advanceWidth is 0 (glyph ids 317, 318, 418, 3073, 3075, 3078, 3079, 3081,
  3090, 3097, 3156, 3178), at ppem 9–58 and 75. In the same glyph columns 255
  sits next to 0 and 1: it is a hinted advance of −1 px that the font tool
  wrote modulo 256. It also makes the stored maxWidth 255 in 22 of
  Jomolhari's 23 records. The values are kept as stored, because these are
  the bytes hdmx consumers read. Every other value in the series is 0–245
  (Jomolhari's other values are at most 151).
