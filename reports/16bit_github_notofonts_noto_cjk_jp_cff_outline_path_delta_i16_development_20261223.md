# Noto CJK JP CFF Type 2 outline path delta int16 development

## Outcome

Accepted `github_notofonts_noto_cjk_jp_cff_outline_path_delta_i16`. The recipe decodes the relative outline operands stored in the CFF Type 2 charstrings of the 14 static Japanese Noto Sans CJK and Noto Serif CJK OpenType/CFF fonts. Horizontal and vertical operands are written as two single-component int16 series.

This family is distinct from the accepted font material:
- `google_fonts_glyf_coordinates_i16` holds absolute TrueType quadratic points from 3 Latin fonts.
- `google_fonts_ofl_gvar_glyph_deltas_i16` holds variable-font variation deltas, which are zero-heavy.

This recipe preserves the relative cubic-Bézier construction operands of a CID-keyed, ideograph-heavy design, exactly as Type 2 stores them. The modality (glyph outline geometry at 16 bits) already exists locally and downstream (`truetype_simple_glyph_coordinates_i16`), so the novelty is new content in a known modality.

## Source and rights

- Source: `github.com/notofonts/noto-cjk` at commit `f8d157532fbfaeda587e826d4cd5b21a49186f7c`
- Files:
  - `Sans/OTF/Japanese/NotoSansCJKjp-{Thin,Light,DemiLight,Regular,Medium,Bold,Black}.otf`
  - `Serif/OTF/Japanese/NotoSerifCJKjp-{ExtraLight,Light,Regular,Medium,SemiBold,Bold,Black}.otf`
- Download bytes: 285,370,544 for the fonts, plus 2 × 4,301 bytes for the LICENSE files.
- Pinning: each font is checked against its size, SHA-256 and git blob SHA-1 in `scripts/fonts.tsv`. Every file must also start with `OTTO`, contain a `CFF ` table and have unitsPerEm = 1000.
- License: SIL Open Font License 1.1.
  - `Sans/LICENSE` and `Serif/LICENSE` are byte-identical, with sha256 `6a73f9541c2de74158c0e7cf6b0a58ef774f5a780bf191f2d7ec9cc53efe2bf2`.
  - Each font's own `name` table carries the OFL 1.1 licence description (nameID 13) and URL (nameID 14), with copyright Adobe 2014–2021 (Sans) and 2017–2024 (Serif).
- Excluded as near-duplicates: the SC/TC/KR/HK regional builds and Mono share most of their outlines with JP, and the OTC, variable and subset builds repackage the same designs.

## Shape and conversion

Each natural record is one static font file: its complete CharStrings INDEX of 65,535 CID glyphs, whose glyphs share global and per-FD local subroutines.

`scripts/cff_paths.py` (pure standard library) parses:
- the sfnt directory
- the CFF header and the Name, Top DICT, String and Global Subr INDEXes
- CharStrings, FDArray (each FD's Private DICT and local Subrs) and FDSelect (format 3, 18 FDs)

It then runs a Type 2 interpreter over every glyph in glyph-id order:
- `callsubr`/`callgsubr` are expanded with the 107/1131/32768 bias.
- The width is dropped only on the first stack-clearing operator.
- Stems are counted, including implicit vstems, and `(nstems+7)//8` mask bytes are skipped.

Path operands are routed to dx or dy as specified in TN5177. No value is accumulated, scaled or inferred. Never emitted: widths, stem hints, mask bytes, subroutine indices and the flex depth operand.

Fractional 16.16 operands (all x.5) occur 16,528–106,328 times per font. Every one is consumed by a stem-hint operator, and `fixed_fraction == fraction_in_hints` in every font. A fractional path, moveto, width or subr operand fails the build. Emitted values are therefore exact stored integers.

The build fails on any glyph failure, on any operand beyond ±4000, and on any cumulative endpoint outside the head bbox. Observed failures: 0 of 917,490 glyphs.

## Accepted output

| series | samples | values | bytes | range | zeros |
|---|---|---|---|---|---|
| `cff_path_dx_i16` | 14 | 98,550,844 | 197,101,688 | −2860..2930 | 346,306 (0.35%) |
| `cff_path_dy_i16` | 14 | 97,633,188 | 195,266,376 | −2860..2860 | 1,744,906 (1.79%) |

- Primary samples: 28 (14 fonts × 2 series)
- Primary values: 196,184,032
- Primary bytes: 392,368,064
- Values per sample:
  - Sans: 4.89–4.99 M per series
  - Serif: 8.97–9.15 M per series
  - Median: 6,983,313
- Distinct values per sample: about 1,860–1,980; largest mode share 3.4%
- Empty glyphs: 11 per Sans font and 211 per Serif font
- Strict v2: STRONG.
  - dx: best_bf 2.207, production gap −17.9%
  - dy: best_bf 2.363, production gap −6.4%
  - Nearest family for both is ITS_LIVE L8 vy (fdist 0.19 / 0.21), not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passed with no warnings.
- **verify.sh:** I ran it myself and it succeeded in 27 s, covering the selftest, download pins, a full re-decode with byte equality, stats recomputed from the stored int16 values, index and ingest totals, and manifest totals. `build.sh` only reads `$DATA_DIR/downloads`.
- **Upstream pin:** a range GET on the pinned-commit raw URL returned Content-Range `/16467736`, which matches the pin for Sans Regular. The re-fetched `Serif/LICENSE` sha256 matches.
- **Widths against hmtx:** I wrote an independent check outside the recipe. The dropped width operand plus the FD's `nominalWidthX` (or `defaultWidthX` when no width operand is present) equals the `hmtx` advance for 9,363 of 9,363 sampled glyphs in each of Sans Regular, Serif Bold and Sans Thin. This confirms the width and stack handling that decides which operand is first.
- **Bytes:** I read all 28 stored files with `array('h')`. Ranges are consistent with the head bboxes, the sign balance is plausible (dy symmetric, dx leaning positive), there is no fill, and 10–24% of values per font fall outside int8, so the width is honest.
- **Near-duplicates:** comparing 676 glyphs across weights gives 2–3 identical glyphs and 1–22% positional dx equality. Long-window LZMA cross-sample gain is 0.3–2.4%, so the weights are correlated designs but distinct samples.
- **Novelty:** `novelty.py` matched no source or terms (I used a /tmp wrapper because a bracketed URL in another recipe crashes `urlparse`). Glyph outlines already exist at 16 bits (local glyf and gvar, downstream `truetype_simple_glyph_coordinates_i16`), so I labelled it `new_content_same_modality` instead of the scout's `new_quantity`.
- **Screener deviation:** accepted, because it preserves the rule's purpose (only exact integers are emitted).
- **Minor follow-up (not blocking):** README §Novelty still says "Strict v2 has not been run yet" and describes the dx-only fallback. The measured result above supersedes it.
