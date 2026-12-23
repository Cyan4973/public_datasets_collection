# github_notofonts_noto_cjk_jp_cff_outline_path_delta_i16

Signed int16 relative outline displacements decoded from the CFF Type 2
charstrings of the 14 static Japanese Noto CJK OpenType/CFF fonts, in two
single-component primary series:

- `cff_path_dx_i16`: horizontal operands of the path-construction operators
- `cff_path_dy_i16`: vertical operands of the path-construction operators

One font file is one sample in each series: the complete CharStrings INDEX
(65,535 CID glyphs) in glyph-id order, with operands in charstring order after
subroutine expansion. Units are font design units of a 1000-unit em.

## Source

- Repository `github.com/notofonts/noto-cjk`, commit
  `f8d157532fbfaeda587e826d4cd5b21a49186f7c` (main/HEAD on 2026-12-23, from
  `git ls-remote`).
- `scripts/fonts.tsv` pins the 14 files with path, size, SHA-256 and git blob
  SHA-1 (285,370,544 bytes in total):
  - `Sans/OTF/Japanese/NotoSansCJKjp-{Thin,Light,DemiLight,Regular,Medium,Bold,Black}.otf`
  - `Serif/OTF/Japanese/NotoSerifCJKjp-{ExtraLight,Light,Regular,Medium,SemiBold,Bold,Black}.otf`
- How the list was resolved: the blob SHA-1s come from a blobless clone's
  tree at the pinned commit. The anonymous GitHub contents API was
  rate-limited. The SHA-256s were computed from the same blobs, and the
  blob SHA-1s were re-checked with `git hash-object`.
- Provenance: Noto Sans CJK and Noto Serif CJK are the Google-branded releases
  of the Pan-CJK typefaces that Adobe also publishes as Source Han Sans and
  Source Han Serif. Adobe and Google developed them jointly. The Japanese
  (`jp`) files are the region-specific subset OTFs, which default to Japanese
  glyph forms.
- Weights are not independent designs. The Sans weights are interpolated from
  design masters. As a result, the seven Sans fonts share their glyph
  structure: their operand counts per font fall within about 1.3% of each
  other (4.89 to 4.99 million per series). Their values differ, and the files
  are not byte-identical. The Serif weights behave the same way, with 8.97 to
  9.15 million operands per series. Consider the 14 samples as 2 designs x 7
  correlated weights.
- Exclusions: the SC/TC/KR/HK regional builds and the Mono fonts share most
  of their outlines with JP, and the OTC/variable/subset builds repackage the
  same designs. All are left out as near-duplicates.
- License: SIL Open Font License 1.1. `Sans/LICENSE` and `Serif/LICENSE`
  (byte-identical, 4,301 bytes) start with "This Font Software is licensed
  under the SIL Open Font License, Version 1.1." Both are downloaded and
  checked.

## Quantity and conversion

`scripts/cff_paths.py` (pure stdlib) parses the sfnt table directory, then the
`CFF ` table:

- the header and the Name, Top DICT, String and Global Subr INDEXes
- CharStrings (op 17)
- FDArray (12 36), which gives each FD's Private DICT (op 18) and that DICT's
  local Subrs (op 19)
- FDSelect (12 37). Formats 0 and 3 are implemented; these fonts use format 3
  with 18 FDs.

The script then interprets each glyph's Type 2 charstring:

- Operands: 32–246, 247–254, 28 (int16) and 255 (16.16 fixed).
- `callsubr`/`callgsubr` apply the bias by subr count (107 / 1131 / 32768),
  for both local and global subrs. Nesting is limited to 10 and the stack to
  48.
- The advance width is dropped only on the first stack-clearing operator.
- Stems are counted, including implicit vstems before `hintmask`/`cntrmask`,
  and `(nstems+7)//8` mask bytes are skipped.
- Path operands are routed to the dx or dy axis as specified in Adobe TN5177:
  - `rmoveto`, `rlineto`, `rrcurveto`, `rcurveline`, `rlinecurve`, `flex`:
    pairs (fd is not emitted)
  - `hmoveto` → dx, `vmoveto` → dy
  - `hlineto`/`vlineto`: alternating axes, starting horizontal or vertical
  - `hhcurveto`: optional leading dy1, then dxa dxb dyb dxc
  - `vvcurveto`: optional leading dx1, then dya dxb dyb dyc
  - `hvcurveto`/`vhcurveto`: 4-operand groups that alternate their start
    axis. An optional final fifth operand is the end coordinate that would
    otherwise be implicit.
  - `hflex`, `hflex1`, `flex1`: only explicit operands. For `flex1`, d6 goes
    to dx when |Σdx| > |Σdy|, otherwise to dy.
- Implicit values that the charstring does not store are never invented (the
  0 of `hlineto`'s other axis, the implicit dy of `hflex`).

Never emitted: widths, stem-hint operands, mask bytes, subroutine indices, flex
depth, glyph lengths or offsets. The recipe has no auxiliary series.

### Deviation from the screener's fixed-point rule

The screener asked the build to fail on any 16.16 fixed operand (op 255) with
a nonzero fraction. This recipe does not apply that rule as written. In every
pinned font, fractional 16.16 operands do occur, all as half-unit values (x.5,
for example 69.5 or 31.5). The first build attempt under the literal rule
failed on 5,867 to 35,915 glyphs per font. The interpreter now tracks where
each fractional operand is consumed:

- Fractional operands are accepted only when a stem-hint operator consumes
  them (hstem, vstem, hstemhm, vstemhm, or an implicit vstem before
  hintmask/cntrmask). Hint operands are never emitted.
- A fractional operand used as a path, moveto, width or subroutine-index
  operand is still a glyph failure, and any glyph failure fails the build.
- The build also fails if a font's count of fractional operands
  (`fixed_fraction`) differs from the count consumed by hints
  (`fraction_in_hints`).

Observed on all 14 fonts: `fixed_fraction == fraction_in_hints` (16,528 to
106,328 per font), and no fractional width or path operand. Every emitted
value is therefore an exact integer as stored. If the judge requires the
literal rule, no glyph-complete build of these fonts is possible and the
candidate should be abandoned.

### Strictness and observed behaviour

A glyph fails on any of the following:

- an operand-count error
- a fractional 16.16 operand used as a path, moveto, width or subr-index
  operand
- a path operand outside ±4000
- a cumulative outline point (starting from (0,0)) outside the font's `head`
  bbox
- an unsupported operator (arithmetic/storage escapes, `seac`-style
  `endchar`)
- stack overflow
- a charstring that runs off its end

The build aborts unless every font yields exactly 65,535 glyphs with 0
failures.

Results of a local run on the pinned files:

- 0 failures in all 14 fonts.
- Fractional 16.16 operands exist: all are half-unit values (x.5), from
  16,528 per font (Sans Thin) to 106,328 (Serif SemiBold). Every one was
  consumed by stem hints (`fixed_fraction == fraction_in_hints` in every
  font). No fractional value reaches a path operand.
- No `flex`/`hflex`/`hflex1`/`flex1` operators occur in these fonts. The flex
  code paths are covered only by the synthetic self-test.
- Empty glyphs (no outline): 11 per Sans font and 211 per Serif font.
- The Sans Regular output matches the scout's independent probe parser
  exactly: dx 4,949,879 and dy 4,977,822 values.

`selftest` checks the interpreter against hand-computed answers:

- every operand encoding, including integral and fractional 16.16
- width handling on every stack-clearing operator
- `hintmask` with implicit vstems and 8/9/10-stem mask lengths
- all three bias tiers, nested subrs and `endchar` inside a subr
- every path operator, including all odd/even forms of hh/vv/hv/vhcurveto
  and all four flex operators
- failure cases
- complete synthetic CID-keyed OTTO fonts with FDSelect formats 0 and 3 and
  per-FD local subrs

## Realized output (local scratch run on the pinned files)

| series | files | values | bytes | range | zeros | outside int8 |
|---|---|---|---|---|---|---|
| `cff_path_dx_i16` | 14 | 98,550,844 | 197,101,688 | -2860..2930 | 0.35% | ~11–24% per font |
| `cff_path_dy_i16` | 14 | 97,633,188 | 195,266,376 | -2860..2860 | 1.79% | ~10–19% per font |

- Total primary size: 392,368,064 bytes.
- Per font: about 4.9 M values per series for Sans and about 9.0–9.2 M for
  Serif.
- About 1,860 to 1,980 distinct values per sample.
- Most common value per sample: 1.0–3.4% of values (dx peaks near +3..+16,
  dy peaks at 0/+5/+29).
- zlib-9 on the first 4 MB of each dx sample: 1.75–2.05.
- Sans and Serif use the same unit, range and generation pipeline (UPM 1000,
  Type 2 charstrings from the same Adobe toolchain). Serif has more short
  segments (a smaller share of values outside int8). Both stay in one family.

## Novelty

- No CFF/PostScript outline material exists locally at any width.
- Nearest local families:
  - `google_fonts_glyf_coordinates_i16`: absolute TrueType (quadratic) point
    coordinates from 3 Apache Latin fonts.
  - `google_fonts_ofl_gvar_glyph_deltas_i16`: variable-font variation deltas,
    which are 21–34% zeros. That recipe excluded the Noto CJK variable fonts
    by its size cut.
- This recipe adds a new quantity and representation: relative cubic-Bezier
  outline deltas, as Type 2 stores them, for ideograph-heavy CJK designs.
- Strict v2 has not been run yet; it runs in the build phase. dx and dy have
  different zero fractions and modes. If the gate flags them as sibling
  clones, the fallback is to keep `cff_path_dx_i16` only.

## Scripts

- `download.sh`: curl (`-fL -C -`, retry, stall-based speed limit, no
  max-time) fetches the 14 fonts and 2 LICENSE files into
  `$DATA_DIR/downloads/<id>/`. It then validates size, SHA-256, git blob
  SHA-1, the `OTTO` magic, the presence of the `CFF ` table,
  `unitsPerEm == 1000`, and the exact OFL text. Invalid files are deleted.
- `build.sh`: selftest, download re-check, then decoding of all fonts (14
  parallel workers, about 30 s). It writes
  `$DATA_DIR/samples/<id>/<series>/<font>.i16le.bin`,
  `$DATA_DIR/index/<id>/samples.jsonl` and
  `$DATA_DIR/filtered/<id>/ingest_stats.json` (per-font operator,
  fraction, mask and value statistics).
- `verify.sh`: selftest and download re-check, then an independent re-decode
  of every font with a byte comparison against the stored samples. It
  recomputes count, min, max, distinct values, zeros and mode from the stored
  int16 values, and rejects degenerate samples (< 100 distinct values, a
  single value ≥ 50%, values outside ±4000). It also checks the index rows,
  the stray files, the ingest totals, and the manifest's `sample_count` and
  `total_size_bytes`.

Logs go to `$DATA_DIR/logs/<id>/{download,build,verify}.latest.log`.
