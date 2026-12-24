# Google Fonts static TTF hdmx hinted device advance width uint8 development

## Outcome

Accepted `google_fonts_static_ttf_hdmx_device_advance_width_u8`. Each sample is the TrueType `hdmx` (Horizontal Device Metrics) table of one static Google Fonts TTF at a pinned commit. The table gives the hinted advance width of every glyph in whole device pixels, at each pixels-per-em size the font tools precomputed.

This family is distinct from the existing font families:
- `google_fonts_glyf_coordinates_i16`: outline coordinates from 3 apache fonts, which this recipe excludes.
- `google_fonts_ofl_gvar_glyph_deltas_i16`: variable fonts, which carry no hdmx.
- IBM Plex GPOS kerning i16.
- Noto CJK CFF path deltas i16.
- OpenMapTiles SDF glyph rasters u8.

Nothing local or downstream holds rasterizer device-metric tables at any width.

## Source and rights

- Source: github.com/google/fonts at commit `ba5b6e57f9ba58c967fbe54dafb5eaa12fcc77c9`, fetched from commit-pinned `raw.githubusercontent.com` URLs.
- Population: 3,116 static `*.ttf` under `ofl/` and `apache/` were each probed with a range GET of the table directory. Excluded before probing: `ufl/`, and `apache/aclonica`, `apache/specialelite` and `apache/robotoslab`, which the glyf recipe ingests. 108 of the probed fonts carry `hdmx`, and no probe failed. 6 `apache/jsmath*` fonts are rejected because their family directory ships no licence file. That leaves 102 pinned fonts (22,368,280 bytes).
- Pins: `scripts/fonts.tsv` records size, git blob SHA-1, numGlyphs, hdmx offset/length/checksum/SHA-256 and record and value counts for each font. Every font and licence file is checked against its git blob SHA-1.
- Licences of the kept fonts: SIL OFL 1.1 (87 fonts), SIL OFL 1.0 (1 font, `ofl/jomolhari`) and Apache-2.0 (4 fonts: justanotherhand, rocksalt, syncopate). Each family's licence text is downloaded and checked for the expected text. All three licences permit use, modification and redistribution with notice. The samples are numeric metric extracts, and no font files are redistributed.

## Shape and conversion

- Natural record: one static font file's complete `hdmx` table.
- Decoding: parse the sfnt directory, read `maxp.numGlyphs`, then parse the `hdmx` header (`uint16 version`, `int16 numRecords`, `uint32 sizeDeviceRecord`) and each DeviceRecord (`pixelSize`, `maxWidth`, `widths[numGlyphs]`, pad to 4).
- Primary stream: the concatenation of `widths[]` over records in stored order (strictly ascending ppem), then glyph id, as raw uint8.
- Dropped: `pixelSize`, `maxWidth` and the padding. No auxiliary series is emitted.
- Strict parse:
  - version == 0
  - sizeDeviceRecord == pad4(numGlyphs+2)
  - exact table length
  - ascending ppem
  - max(widths) == maxWidth
- Build drops, logged in `ingest_stats.json`:
  - 4 monospaced AnonymousPro styles: degenerate, with 3 distinct values.
  - 6 near-duplicates: B612Mono-Regular, -Italic and -BoldItalic vs B612Mono-Bold; CarroisGothicSC vs CarroisGothic; MiltonianTattoo vs Miltonian; PalanquinDark-Regular vs Palanquin-Bold.
  - Near-duplicate rule: an aligned glyph-column match ≥ 0.5. Among kept pairs the maximum is 0.236, and the weakest drop scores 0.736.
- Jomolhari: 89 values of 255 sit on 12 glyphs whose hmtx advance is 0. They are a hinted −1 px advance stored modulo 256 and are kept as the bytes hdmx consumers read.

## Accepted output

- Pinned fonts: 102. Kept: 92 (56 families). Dropped: 10.
- Primary samples: 92
- Primary values / bytes: 1,384,102
- Values per sample: min 4,032 (Electrolize), median 9,382.5, max 76,659 (Jomolhari, 3,333 glyphs × 23 sizes)
- Pooled distinct values: 230. H0 5.59 bits. Zero fraction 1.7%. Top value share 4.4%.
- Index `samples.jsonl` SHA-256: `208aa985e027898a698ef7a61ac0157db2b98acae4cab66ada5acdc2f310d4a4`
- Aggregate decoded SHA-256 (index order): `e81c2bbb442a90dbc5c14139d6d1e2233528c654134746e52810cddc687714ce`
- Strict v2: STRONG. best_bf 2.38 (top op `zl.sparse_num`), production geomean 1.96, gap −15.0%. Nearest family is `spdf_de1_sai_uv_spin_scan_auroral_image_compressed_counts_u8` (fdist 0.2605, d_bf 0.126, not a clone). No redundant, sibling, fill or interleave flags.

## Judge checks

- **Mechanics.** `gate.py` passes with no warnings, and `manifest.toml` parses with `tomllib`.
- **Reproducibility.** I ran `verify.sh` myself: selftest ok, check-downloads ok (102 fonts, 59 licence texts), verify ok (92 / 1,384,102 / 230 distinct / median 9,382.5 / 10 dropped). `build.sh` uses local files only.
- **Bytes.** My own stdlib `struct` parser covers the table directory, maxp, head.unitsPerEm, hhea/hmtx and hdmx. It reproduces all 92 samples byte for byte.
  - 94.4% of values equal `round(adv·ppem/upem)`. The deviations are genuine hinting: −1: 30,119, +1: 44,939, |d|≥2: 2,237.
  - Per sample: 32-196 distinct values, H0 3.9-6.4 bits.
  - No duplicate SHA-256s. The highest byte equality between kept same-length fonts is 0.621 (Simonetta-Black vs BlackItalic).
- **Jomolhari.** All of the repaired documentation checks out: 89 values of 255, 12 glyphs all with hmtx advance 0, ppem 9-58 and 75, maxWidth 255 in 22 of 23 records, non-255 maximum 151. The maximum over all other fonts is 245.
- **Population.** I recounted from the builder's discovery cache. tree.txt holds 3,939 TTFs (3,133 static), giving 3,116 candidates; all were probed with 0 errors, and 108 carry hdmx.
- **Rights.** I read the licence texts on disk. The OFL 1.1 and Apache 2.0 headers are present, and the Jomolhari OFL 1.0 text contains its permission grant. I found no credentials in any script.
- **Novelty.** `novelty.py --terms`, `--type/--instrument/--archive` and `--vocabulary` find no hdmx or device-metric family at any width. `--url` crashes on the known IPv6-parse bug, so I grepped manifests for the google/fonts host instead.
- **Caveats.**
  - The set is small (1.38 MB), but it is the complete population at the commit.
  - The Palanquin and PT Sans/Serif families supply about 54% of the bytes, because they have many glyphs and styles. Their weights are distinct (byte equality ≤ 0.62), so this is the natural population rather than padding.
