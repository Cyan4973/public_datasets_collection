# IBM Plex static OTF GPOS pair-kerning XAdvance int16 development

## Outcome

Accepted `ibm_plex_adobe_source_otf_gpos_pair_kerning_xadvance_i16`: one primary series, `plex_gpos_pair_kerning_xadvance_i16`. It holds the horizontal pair-kerning adjustments (OpenType GPOS lookup type 2, ValueRecord XAdvance) of every static CFF `.otf` font in three pinned IBM Plex releases.

Kerning is a new quantity for the corpus. The font families already accepted hold:
- glyph outline coordinates (`google_fonts_glyf_coordinates_i16`)
- variable-font gvar point deltas (`google_fonts_ofl_gvar_glyph_deltas_i16`)
- CFF outline path deltas (`github_notofonts_noto_cjk_jp_cff_outline_path_delta_i16`)
- glyph SDF bitmaps (`github_openmaptiles_fonts_v2_glyph_sdf_bitmap_u8`)

None of them carries GPOS positioning data.

The candidate id names Adobe Source, but the realized scope is IBM Plex only. Source Sans 3 and Source Serif 4 were left out to keep one kerning regime: they have about 78% zeros against 35–51% for Plex. The manifest and README state this.

## Source and rights

| tag | asset | bytes | SHA-256 |
|---|---|---|---|
| `@ibm/plex-sans@1.3.6` | ibm-plex-sans.zip | 10,159,915 | `a52bd405930040a6bfdb5c8aff67f1b7205538999986e2186d8f8895ca6a5de1` |
| `@ibm/plex-sans-condensed@2.3.1` | ibm-plex-sans-condensed.zip | 9,612,300 | `baefcf09fd447d5c8c1b29fa8543a603d5d3c4766a9a495b5eaeaeeff6e5ed86` |
| `@ibm/plex-serif@2.0.0` | ibm-plex-serif.zip | 9,272,432 | `c006b095c47b919c6c8d78319e9e628745033f5db94507c1c9dfe4b35dd51f1e` |

- Total download is 29,044,647 bytes, all public anonymous GitHub release assets.
- License: SIL Open Font License 1.1. Every zip bundles an identical `LICENSE.txt` (4,456 B, SHA-256 `7e6b2818…07da`) that reads: "Copyright © 2017 IBM Corp. with Reserved Font Name "Plex". This Font Software is licensed under the SIL Open Font License, Version 1.1", followed by the full OFL text.
- `download.sh` and `verify.sh` both check the license. OFL permits use, study, modification and redistribution.
- The emitted arrays are numeric extractions from the fonts, not fonts. The copyright line and the OFL text should travel with any redistribution.

## Shape and conversion

- Each natural record is one static CFF font: 16 per family (8 weights, upright and italic).
- From each font's GPOS LookupList, every PairPos lookup is emitted in stored order. Each font has 3 such lookups, all referenced by the `kern` feature, with 4 subtables each in format order 1, 1, 2, 2.
- Format 1 PairValueRecords are read in coverage and record order. Format 2 class matrices are read in full, row-major, zeros included.
- Each XAdvance is a big-endian FWORD, copied exactly and written as little-endian int16.
- The build fails on any valueFormat other than `0x0004`/`0`, on unitsPerEm ≠ 1000, on non-CFF fonts, and on structural errors.
- The four MarkBase lookups (`mark` feature) are not emitted.
- The TTF, WOFF, WOFF2 and EOT copies are ignored. Mono, the variable fonts and the non-Latin Plex families are out of scope.

## Accepted output

- Samples: 48 (all unique by SHA-256)
- Primary values: 973,011
- Primary bytes: 1,946,022
- Per sample: minimum 18,498, median 20,230.5, maximum 21,110 values. About 3.8k–5.7k values per font come from Format 1 records and 14.7k–16.3k from Format 2 matrices.
- Value range: −240..145; 308 distinct values overall.
- Zero share: 43.7% overall, 35–51% per font. The next most common values are −10, 10, −20, 20 and −5.
- Multiples of 5: 79.7–98.8% in the 18 master fonts (Thin, Regular, Bold and their italics), 55–65% in the 30 interpolated fonts.
- Aggregate SHA-256 of the samples concatenated in sample_path order: `e37cd0c6e87b198466e718f3d724758446eb036660525e0af6f00938e8df9243`
- Strict v2: OK. best_bf 3.731 (top op `zl.tokenize_numeric_sorted`), gap_pct +4.31. Nearest is `google_fonts_ofl_gvar_glyph_deltas_i16:gvar_point_deltas_y_i16` (fdist 0.165, d_bf 0.246, c_top3 0.337), not a clone.

## Judge checks

- `tools/autocollect/gate.py` passed with no warnings. I re-ran `verify.sh`: the synthetic self-test passed, and the independent re-decode matched all 48 samples together with the index, stats and manifest totals.
- I wrote a separate struct-only GPOS decoder under `/tmp/autocollect/plexk/` and ran it on the three zips. It reproduced all 48 sample files byte for byte. It also confirmed that the PairPos lookups are exactly the `kern` feature's lookups [0, 1, 2], that the MarkBase lookups [3–6] are excluded, and that UPM is 1000.
- I compared every pair of fonts on aligned cells. The highest share of equal nonzero cells is 21% (Serif MediumItalic and SemiBoldItalic), so the interpolated weights are not near-duplicates.
- I opened the bundled `LICENSE.txt` in each zip: same SHA-256 in all three, OFL 1.1, Copyright IBM Corp. No credentials or network calls in `build.sh` or `verify.sh`.
- Novelty:
  - `novelty.py --terms` and `--type`/`--instrument`/`--archive` matched nothing but this candidate.
  - `novelty.py --url` crashed on a malformed URL in another recipe, so I grepped the source host and paths by hand. IBM Plex appears only in the gvar recipe, which uses Google Fonts' variable TTF and a different table.
- Known nits:
  - The id keeps "adobe_source" even though the scope is Plex only.
  - The README says master weights are 80–99% multiples of 5; the measured range is 79.7–98.8%.
