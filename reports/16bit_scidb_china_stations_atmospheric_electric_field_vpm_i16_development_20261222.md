# ScienceDB Chinese-station atmospheric electric field int16 development

## Outcome

Accepted `scidb_china_stations_atmospheric_electric_field_vpm_i16`. It is one primary int16 series of the near-surface vertical atmospheric electric field (potential gradient), measured by ground field mills at a Chinese atmospheric-electricity station network. Each kept station-day file is one sample.

No local, staging, registry or downstream family records an atmospheric electric field, field mill or potential gradient at any width. The nearest families measure different physical quantities: EarthScope magnetotelluric telluric counts (i32), ground magnetometers, and lightning event streams. The novelty is labelled `new_quantity` rather than a new modality, because 1-D 1 Hz station sensor series already exist in the corpus.

## Source and rights

| DOI | ScienceDB dataSetId | Stations (file code) | Period | Files | Bytes |
|---|---|---|---|---|---|
| 10.57760/sciencedb.space.02503 (V1) | 166c3a324c394d6c955bcb83fdc7df4f | 123 (363), 124 (28), 024 (27) | 2022 | 418 | 458,320,735 |
| 10.57760/sciencedb.space.0033x (V1) | 01e5136d90c643048addb91e96a7f1b3 | 023, 123, 185 (115 each) | 2025-08-01..11-30 | 345 | 461,175,028 |

- License: CC BY 4.0. Both DataCite records carry `rightsIdentifier = cc-by-4.0` and `rightsUri = https://creativecommons.org/licenses/by/4.0/legalcode` at dataset level. space.0033x also lists COAR open access `c_abf2`. The DataCite `sizes` match the pinned file totals exactly.
- Access: anonymous `download.scidb.cn` URLs, resolved from ScienceDB `getAllUrl` and `childrenFileListByPath` (documented in `discover.sh`). Size and MD5 are pinned per file in `sources.tsv`.
- Attribution: Wen, Li (2025), doi:10.57760/sciencedb.space.02503; Lei Li (2026), doi:10.57760/sciencedb.space.0033x.
- Station codes: the 2025 DOI identifies 23 = Chuxiong, 123 = Lufeng and 185 = Zhuanghe. The mapping of 2022 codes 24 and 124 to town names is not stated in the metadata, so the recipe uses only the codes.

## Shape and conversion

- Natural record: one `EF_<station>_<YYYYMMDD>.dta` CRLF text file. Each row reads `HH:MM:SS<1-2 spaces><kV/m decimal>`, with at most 3 decimals.
- Conversion: integer string arithmetic, V/m = sign × (int(I)·1000 + int(FFF right-padded to 3 digits)). Each code is exactly the published value. Values are packed as little-endian int16.
- Row handling: rows are emitted in file order. Duplicate or skipped seconds and the 2025 files' 23:59:5x previous-day start rows are kept. Timestamps go only into the index (first/last second, count of non-unit steps).
- Malformed lines are fatal. The only tolerance is a NUL-only suffix after the final CRLF, which occurs once (`space0033x/EF_123_20251013.dta`, 160 bytes, MD5 matches the listing).
- Exclusions are whole files, never clipping. A file is excluded if it has fewer than 1,000 rows (1 file, 274 rows), any value outside int16 (24 station-123 storm or saturation days, up to -55,883..48,500 V/m), or is constant (none). The list is pinned in `manifest.toml` and re-derived by `verify.sh`.
- Quantization: the instrument resolves about 2.5 V/m. 2025 codes end in {0,3,5,8}; 2022 codes end in {0,2,3,5,7,8}. This is the same published 1 V/m lattice with a different rounding phase, and the README documents it.
- Known quality notes, documented and kept as published: 24 station-185 days in Aug–Oct 2025 sit near a noise floor, and 7 station-124 days in Oct 2022 have a negative baseline.

## Accepted output

- Source files validated: 763 (919,495,763 B)
- Files excluded: 25 (24 int16 overflow, 1 thin)
- Primary samples: 738. By station: space02503 123: 343, 124: 28, 024: 27; space0033x 023: 115, 123: 110, 185: 115.
- Primary values: 53,941,564
- Primary bytes: 107,883,128
- Sample size: minimum 2,853, median 85,518, maximum 87,424 values
- Global range: -32,395..29,690 V/m. 57.8% of values have |v| > 127.
- SHA-256 over the per-sample SHA-256 list, in index order: `8f3ddca99ca5c74306a5517e868fdf7a76381a962736e7d17b71af718d45f847`
- Strict v2: STRONG. best_bf 9.53 (zl.range_pack), gap_pct -3.6. The nearest family is `tr_ood:cpk_2021_scan_angle_i16` at fdist 0.573 (d_bf 0.12, c_top3 0.13). No redundant series, sibling clones, fill warnings or interleave warnings were reported.

## Judge checks

- `gate.py staging/<id>` passed with no warnings.
- I ran `verify.sh` myself and it succeeded in 2m22s. It re-parses every source with the independent Decimal-based parser, compares every sample byte for byte, checks index fields and sha256 uniqueness, matches the exclusion set against the pin, and checks the manifest totals.
- `build.sh` reads only local downloads and checks MD5 again. Network I/O happens only in curl-based `download.sh` and `discover.sh`, with no credentials.
- Byte inspection with stdlib `struct`:
  - Four random samples matched their raw source rows exactly (e.g. `0.163` → 163, `0.09` → 90), with equal row counts.
  - Per-station ranges and the value histogram (bulk at 0–400 V/m) fit a fair-weather potential gradient with negative and storm excursions.
  - Consecutive differences are dominated by 0, ±2, ±3 and ±5, which points to a single component, not an interleave.
  - In 387 same-date cross-station pairs none had more than 50% equal values, so there is no station duplication.
  - The 31 low-entropy samples (4%) are real non-constant instrument output and are documented.
- Rights: I fetched both DataCite records and confirmed CC BY 4.0 and file totals matching `sources.tsv`.
- Novelty:
  - `novelty.py --url` for both DOIs and scidb.cn returned no matches.
  - The atmospheric-electricity terms matched only this candidate.
  - `--type atmospheric_electric_field --instrument 'field mill' --archive 'Science Data Bank'` returned 0/0/0.
  - The vocabulary has no comparable type.
