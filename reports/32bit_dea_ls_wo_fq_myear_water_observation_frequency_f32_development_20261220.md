# DEA WOfS multi-year water observation frequency float32 development

## Outcome

Accepted `dea_ls_wo_fq_myear_water_observation_frequency_f32` from the Geoscience Australia Digital Earth Australia Water Observations Statistics multi-year summary, `ga_ls_wo_fq_myear_3` dataset version 1.6.0, period `1986--P35Y` (1986-01-01..2020-12-31, Landsat 5 TM / 7 ETM+ / 8 OLI).

The primary series is the product's native float32 `frequency` band. For each 30 m pixel it is `count_wet / count_clear`, the fraction of clear Landsat observations that the WOfS classifier flagged as water. The values are exact float32 rationals in [0, 1], and NaN marks pixels with no clear observation.

This is the first water-observation-frequency material at 32 bits. The nearest local families are:
- `jrc_global_surface_water_occurrence_u8`: integer percent, uint8, a different global JRC product.
- `dea_ls_fractional_cover_pv_npv_bs_u8`: same host, but a different product (unmixing percentages, uint8).

## Source and rights

- Source: DEA public bucket `dea-public-data` (AWS Open Data, ap-southeast-2, anonymous, not requester-pays), `derivative/ga_ls_wo_fq_myear_3/1-6-0/x<XX>/y<YY>/1986--P35Y/*_frequency.tif`.
- 24 COGs, 824,182,244 bytes. Each is pinned by size, SHA-1 (cross-checked against the producer's `.sha1` sidecar) and ETag in `sources.tsv`.
- Each tile's `stac-item.json` is checked for product, version 1.6.0, maturity `final`, region code, period and frequency asset shape [3200, 3200].
- License: CC BY 4.0. The DEA product page states "Released under Creative Commons Attribution 4.0 International Licence" and "© Commonwealth of Australia (Geoscience Australia)". The DEA Explorer STAC collection `ga_ls_wo_fq_myear_3` declares `"license": "CC-BY-4.0"`.
- Citation: Mueller, N. 2022, doi:10.26186/146091.
- Note: the live STAC collection now serves v2.1.0 (`1987--P39Y`). v1.6.0 is a superseded version of the same product that is still published in the producer's bucket. The recipe pins it by checksum.

## Shape and conversion

- Natural record: one published 96 km DEA Collection 3 summary tile (GDA94 / Australian Albers, EPSG:3577), i.e. IFD0 of `<tile>_frequency.tif`, 3200 × 3200 float32 at 30 m. Tiles are written whole, row-major (y, x).
- Decode, in pure stdlib Python:
  - parse the classic little-endian TIFF IFD0 (BitsPerSample 32, SampleFormat 3, Compression 8, Predictor 3, 800 × 800 tiles);
  - zlib-inflate each tile, then per 3200-byte row undo the byte-wise horizontal difference and de-interleave the 4 byte planes (MSB first) into little-endian float32;
  - place the tiles in raster order.
- No rescaling, resampling or remapping. Overviews and the `count_wet` / `count_clear` bands are not emitted or downloaded.
- Selection is a mechanical screen over all 1,427 `1986--P35Y` keys, with every outcome recorded in `screen.tsv`:
  1. every IFD0 tile must have ≥ 900,000 compressed bytes, which rejects fill-dominated tiles (1,097 rejected);
  2. the 100 × 100 overview must be ≤ 2% NaN (94 rejected);
  3. at least 5% of overview pixels must be < 0.05, i.e. land is present (188 open-sea tiles rejected);
  4. 24 of the 48 passing tiles are taken at an even stride.
- The resulting sample is deliberately biased toward land–water mosaics (coasts, estuaries, floodplains) plus 6 dry inland tiles. The README documents this.

## Accepted output

- Population screened: 1,427 P35Y tiles. Passing: 48. Selected: 24.
- Primary samples: 24 (one series, `dea_wo_fq_myear_water_observation_frequency_f32`).
- Primary values: 245,760,000.
- Primary bytes: 983,040,000 (40,960,000 per sample).
- Sample size: 10,240,000 values for every sample (minimum, median and maximum).
- Distinct values per grid: 21,821–151,102.
- Largest grid mode share: 0.546 (x17y19, 0.0). Largest 800-row band mode share: 0.591.
- NaN: 26,346 values in total; largest per-grid share 0.00044.
- Rational-lattice share (float32(p/q), q ≤ 4000): 1.0000 on every grid.
- Aggregate decoded SHA-256 (index order): `65f6b7ae3d3a43998a36f88500308a872c43e6d09109d8f2d60e63f96baf36c7`.
- Strict v2: OK. best_bf 3.07 (`zl.range_pack`), gap_pct -0.08, nearest family `thingi10k_stl_facet_vertex_z_f32` at fdist 0.2745 (not a clone). No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py staging/<id>`: PASS with no warnings.
- `verify.sh`: re-ran myself, exit 0. All 24 grids are byte-identical to the separately written decoder, and the policy and index checks pass.
- `build.sh`: confirmed local-only (synthetic self-test, then a decode of files under `.data/downloads` with size and SHA-1 checks).
- Bytes, with stdlib `array`/`struct` on 6 grids:
  - values lie in [0, 1]; NaN appears only as 0x7FC00000; no -0.0;
  - 0 of ~9,300 sampled non-0/1 values were off the rational lattice;
  - low-byte entropy is 7.2–8.0 bits, so the full mantissa is used and float32 is the honest width;
  - mean |Δ| across the 800-px tile seams equals the control columns and rows, so placement is correct and the field is spatially smooth;
  - all sample SHA-256s match the index, and there are no duplicates.
- `screen.tsv`: rebuilt the decision counts and the even stride; `sources.tsv` equals the selected keys, with no rule violations.
- Rights: opened the DEA product page (CC BY 4.0 statement) and queried the STAC collection (`CC-BY-4.0`). No credentials in any script; no personal data.
- Novelty:
  - novelty.py terms match only screened-out 8-bit DEA siblings and the 8-bit JRC occurrence family;
  - a host grep finds only the uint8 fractional-cover recipe;
  - the `--type`, `--instrument` and `--archive` queries return 0 matches;
  - `novelty.py --url` with a full URL crashes on a bracketed URL in some other recipe (a tool issue), so I used a direct grep instead.
- Caveats accepted:
  - deliberate content screen (documented and mechanical);
  - three tiles of non-Australian sea and islands that are part of the published grid;
  - pinned v1.6.0 superseded upstream by v2.1.0, a reproducibility risk mitigated by checksums;
  - output close to the 1 GB cap, because the natural record is 41 MB.
