# Luke MS-NFI 2023 pine stem-and-bark biomass uint16 development

## Outcome

Accepted `luke_msnfi_pine_stem_bark_biomass_u16`. It collects 43 forest-dominated ETRS-TM35FIN 1:50 000 map sheets from the Natural Resources Institute Finland (Luke) Multi-Source National Forest Inventory raster map of 2023, theme `bm_manty_runkokuori_`: "Biomass, pine, stem and bark 2023 (10 kg/ha)". Each sample is one sheet's native uint16 raster, written unchanged.

This is a new source for the corpus. The nearest family by subject is `esacci_biomass_v6_agb_100m_tiles_u16`, which is global total above-ground biomass at 100 m in Mg/ha, retrieved from SAR and lidar. This recipe is different in four ways:
- the quantity is species- and compartment-specific (Scots pine, stem plus bark);
- values are k-NN imputed from 51,051 NFI field plots and Sentinel-2 mosaics;
- the grid is 16 m and the unit is 10 kg/ha;
- the raster carries a large sentinel-masked land/water structure.

Strict v2 measured the series STRONG: nearest fdist 0.44 (to `ooi_ce04osps_optaa_acs_spectral_counts_u16`), best ratio 1.49 (`zl.tokenize_numeric_sorted`), Transformer gap −2.96%. There were no redundant series, sibling clones, fill warnings or interleave warnings.

## Source and rights

- Source: `https://www.nic.funet.fi/index/geodata/luke/vmi/2023/bm_manty_runkokuori_vmi1x_1923.tif`. This is Luke's open-data publication point on the Funet/CSC geodata mirror.
- Pinned object: Content-Length 2,992,650,893; Last-Modified Tue, 05 Aug 2025 06:47:26 GMT; ETag `"b2603a8d-63b9898ddbb80"`.
- Header bytes 0–131071 (IFD, TileOffsets, TileByteCounts) have SHA-256 `854f734a29f4528e82af15bab795453e4e62c235c2974511216f403831bc3832`. This hash fixes every tile offset and byte count.
- Licence evidence: `README-2023.txt` (23,090 B, SHA-256 `860e82bb05b4df933f9953ee91c061dbd50097367b4d9dca72f26856c7ce7dd5`, dated 17.3.2025). §1 says: "This work is licensed under the Creative Commons Attribution 4.0 International License". It requires the attribution "©Natural Resources Institute Finland, 2023" and the material name "The Multi-source National Forest Inventory Raster Maps of 2023". Both are kept in the manifest and README.
- Access is anonymous HTTPS byte ranges. No credentials are used and no personal data is present.

## Shape and conversion

- The national raster is 42240 × 73472 px of uint16: 512×512 LZW tiles, Predictor 1, GDAL_NODATA 32767, about 6.2 GB decoded. That exceeds the 1 GB cap, so a bounded subset is required (rule 7).
- Natural record: one official JHS 197 TM35 1:50 000 map sheet (48 km × 24 km = 3000 × 1500 px) × inventory year 2023. README §2 says delivery is split by the NLS TM35 division. Its K2/L2 example implies that Luke delivers files at the 1:200 000 level; the recipe uses the finer 1:50 000 level of the same official hierarchy. Every sheet edge lies on the 16 m grid.
- Selection is metadata-only and fixed before download. The candidates are the 624 sheets fully inside the raster. Each is scored by its overlap-weighted mean LZW TileByteCount, and only sheets scoring ≥ 480,000 are kept. Then the best child of each 1:100 000 parent is kept. This yields 43 sheets in TM35 rows L–W. The list is pinned in `scripts/sheets.tsv` and re-derived at download and at build. The rule favours forest-dominated sheets by design, which keeps sentinel fill low.
- Conversion: the 138 contiguous tile runs (1,041 tiles, 533,682,334 B) are range-fetched. Each tile is decoded with a pure-stdlib TIFF LZW decoder and must decode to exactly 524,288 B. The sheet window is cropped and written row-major (north to south, west to east) as raw little-endian uint16.
- Values:
  - valid estimates are in units of 10 kg/ha;
  - 0 means forestry land with no pine;
  - 32767 means outside forestry land or outside Finland;
  - 32766 means not computable.
- Both sentinels are kept in place and counted.

## Accepted output

- Primary samples: 43 (one per sheet), each 4,500,000 values / 9,000,000 bytes, shape [1500, 3000]
- Primary values: 193,500,000
- Primary bytes: 387,000,000
- Download: 533,813,406 B of tile ranges and header, plus the 23,090 B README
- 32767 (outside forestry land): 20,874,565 values (10.79%); per sheet from 0.46% (V513) to 23.65% (L522)
- 32766 (not computable): 60 values in total (U423: 58, V521: 2)
- Zeros: 14,868,153 (7.68%); per sheet from 2.9% (Q542) to 19.9% (S434)
- Valid (non-sentinel) values: 172,625,375. Per-sheet valid maximum runs from 6,747 (V513) to 15,923 (N434). No value falls in 30001..32765.
- Distinct values: 12,017 overall; per sheet from 5,986 (U523) to 11,220 (N424)
- Maximum single-value share in any sheet: 0.2365

## Judge checks

- `python3 tools/autocollect/gate.py staging/luke_msnfi_pine_stem_bark_biomass_u16`: PASS, no warnings.
- `bash staging/luke_msnfi_pine_stem_bark_biomass_u16/verify.sh`: verify ok. The selftests passed and all 43 sheets were re-decoded with the independent LZW-B decoder and byte-compared row by row. Counts and manifest totals match. `build.sh` reads only local files.
- Bytes, checked with stdlib `array` on L522, Q514, S434, U523 and W433:
  - Valid quantiles are plausible for pine stem+bark biomass (medians 1,037–2,650, p99 3,994–7,885).
  - 72–87% of valid values exceed 255, so 16 bits is the honest width.
  - The last digit is uniform, so there is no quantization lattice.
  - Neighbour differences are about half of random-pair differences, which matches the salt-and-pepper texture of k-NN imputation.
  - There is no discontinuity at 512-px tile seams.
  - Per-tile 32767 share anti-correlates with the header's compressed tile sizes (r = −0.975 on L522, −0.998 on Q542), which confirms the tile-to-window mapping.
- Geometry: I fetched the NLS `mml/dem10m/dem10m_direct.vrt` from Funet into scratch. The recipe's `sheet_bounds` reproduces all 1,523 sheet placements in it with 0 mismatches.
- Rights: I read README-2023.txt §1 (CC BY 4.0, attribution strings), §2 (sentinels, TM35 delivery) and the theme table (`bm_manty_runkokuori_`, 10 kg/ha) myself.
- Novelty:
  - `novelty.py --terms` finds no match outside this candidate.
  - `--url` crashed on an unrelated recipe's bracketed URL, so I grepped manually: no `datasets/` or `staging/` manifest uses nic.funet.fi or luke.fi, and the registry has no rows for it.
  - `--type/--instrument/--archive` returned 0/0/0.
  - Downstream, the 16-bit corpus has only ESA CCI AGB among the biomass families.
- Caveats, all documented and not blocking:
  - The values are model estimates with large pixel-level errors (README §4.4).
  - Only the 2023 year is included; earlier years share the land mask.
  - The selection rule deliberately favours forest-dominated, less compressible sheets.
  - The README's "follows README §2" phrasing is slightly loose about the sheet level, as described in Shape and conversion.
