# Google Fonts OFL variable-font gvar glyph-delta int16 development

## Outcome

Accepted `google_fonts_ofl_gvar_glyph_deltas_i16` from the Google Fonts repository at pinned commit `214da10a99e5a6d390cb7465c4bd217f4d3f41ce`.

This family is distinct from the accepted `google_fonts_glyf_coordinates_i16`:

- The earlier recipe stores absolute simple-glyph outline coordinates of three Apache-2.0 fonts.
- This recipe stores the designer-authored variation deltas of the OpenType `gvar` table. A delta is the signed displacement that one region of variation space (for example, the weight-axis maximum) applies to each stored outline, phantom or composite-component point.
- The source files are different (`ofl/` variable fonts only), and so is the quantity: deltas are zero-heavy and small-signed, with heavy tails.

## Source and rights

- Source: `github.com/google/fonts` raw files at commit `214da10a`.
- Pinned list: `scripts/fonts.tsv` pins 399 fonts by path, size, git blob SHA-1, unitsPerEm and family OFL.txt blob SHA-1.
- Download size: 152,702,560 font bytes plus 1,758,145 bytes of OFL texts.
- How the list was built: a blobless shallow-clone tree listing, then HTTP range probes of each font's `head` table (see `scripts/discover.py`).
- Selection:
  - upright `ofl/<family>/<Name>[axes].ttf` only
  - no `Playwrite*` families
  - TrueType outlines with `gvar`
  - `unitsPerEm == 1000`
  - file size at most 4,000,000 bytes (excludes 20 pan-CJK and large multi-script files)
- License: SIL Open Font License 1.1.
  - Each family's `OFL.txt` is downloaded, checked against its blob SHA-1, and checked for the OFL 1.1 text.
  - OFL 1.1 permits use, study, modification and redistribution. Its only bar is selling the Font Software by itself.

## Shape and conversion

Each natural record is one variable font file, meaning its complete `gvar` table.

Decoding is pure-stdlib `struct`:

- Point counts per glyph come from `head`, `maxp`, `loca` and `glyf`: simple-glyph points, or the composite component count, plus 4 phantom points.
- From the `gvar` header the decoder reads the tuple headers (shared-peak, embedded-peak and intermediate tuples), then the shared and private packed point numbers, then the packed delta runs (zero, int8 and int16).
- No IUP interpolation, scaling or accumulation is applied. Only explicitly stored deltas are emitted.

The parse is strict. Each tuple must be consumed exactly, point numbers must lie below the point count, 32-bit runs are rejected, and only zero padding of at most 3 bytes may follow a glyph's data. A font that fails is dropped from both series.

Because gvar serializes each tuple as an X block then a Y block, and blocks are short (median 7 points over 1,053,421 blocks), the recipe emits two single-component series:

- `gvar_point_deltas_x_i16`
- `gvar_point_deltas_y_i16`

Each is in glyph-id, tuple and stored-point order, as little-endian int16.

A per-glyph outline-delta fingerprint removes near-duplicate families, processed in path order. A font is dropped when at least 50% of its weight already occurs in earlier kept fonts. The rule applies per font, so both series cover the same fonts.

## Accepted output

- Fonts pinned: 399. Kept: 347. Dropped: 52, all near-duplicates, with 0 parse failures.
- Axis counts of kept fonts: 250 one-axis, 84 two-axis, 5 three-axis, 4 four-axis, 4 five-axis.
- Primary files: 694 (347 per series). Primary bytes: 128,685,448.

| series | files | values | bytes | range | zeros | outside int8 |
|---|---|---|---|---|---|---|
| `gvar_point_deltas_x_i16` | 347 | 32,171,362 | 64,342,724 | -2006..3000 | 20.72% | 3.29% |
| `gvar_point_deltas_y_i16` | 347 | 32,171,362 | 64,342,724 | -1594..2970 | 33.65% | 0.57% |

- Values per file: min 3,446, p10 9,881, median 35,222, p90 207,911, max 2,530,284 (Roboto Serif, 7.9% of the values).
- 75 Noto script fonts hold about 32% of the values.
- Strict v2: STRONG.
  - X: best_bf 3.79, top operation `zl.delta_int`, nearest `tr_train:cov_hydrology_vdist` (fdist 0.303, d_bf 0.246), production gap -6.45%.
  - Y: best_bf 4.77, nearest `nasa_pds_cassini_vims_qube_i16` (fdist 0.561), gap -5.9%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I re-ran it; exit 0 in about 20 s. It includes the lossless re-interleave check against `scripts/combined_stream_sha256.tsv` for all 347 fonts.
- **Independent decoder:** I wrote a separate stdlib gvar decoder in `/tmp/autocollect/` that does not import the recipe code. Its X and Y streams match the sample files byte for byte for 40 of 40 randomly chosen fonts.
- **Semantic test:** I used 22 wght-only fonts whose default is the axis minimum.
  - At the wght-max tuple the advance-width delta (pp2.x - pp1.x) is >0 in 13,715 cases, <0 in 1,153 and =0 in 3,096. Bolder means wider, as expected.
  - Phantom pp1/pp2 Y deltas are nonzero in 0 of 32,273 cases.
  - Together these confirm the X/Y assignment and phantom-point indexing.
- **Width:** 325 of 347 X files exceed the int8 range, and int16 is the format's native delta type. The extremes are plausible: Shantell Sans spacing axis 3000, Noto Kufi Arabic -2006..2151, Literata Y 2970.
- **Diversity:** residual fingerprint overlap among kept fonts is 4.58% by value weight (maximum 0.486). All payload SHA-256 values are unique. The low-distinct files (Doto with 9 distinct values, Nabla, Geist Pixel) are genuine pixel/dot fonts.
- **Rights:** all 399 OFL.txt files contain the SIL OFL 1.1 text, and the pinned raw URL returned HTTP 200. The build path has no credentials and no network calls.
- **Novelty:**
  - `novelty.py --url` crashed on a bracketed URL in another scanned recipe (ValueError 'Invalid IPv6 URL'). This is a tool bug; I did host matching with grep instead.
  - Term and breadth-key searches show only absolute-coordinate font families (local `google_fonts_glyf_coordinates_i16`, downstream `truetype_simple_glyph_coordinates_i16`) and downstream raw u8 font container bytes.
  - `--type`, `--instrument` and `--archive` return 0 matches. The label is `new_quantity`.
