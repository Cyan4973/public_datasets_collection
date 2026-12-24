# OpenTopography satellite-stereo (ERDAS LPS) LAZ X int32 development

## Outcome

Accepted `opentopography_satellite_stereo_erdas_lps_laz_x_i32`. It holds the native int32 LAS X record codes of dense photogrammetric surface points matched from Airbus Pléiades stereo or bi-stereo imagery with the Leica Photogrammetry Suite in ERDAS IMAGINE. These are the first spaceborne optical-stereo point clouds in the local corpus.

The family adds new content in a known modality; it is not a new source type. The corpus already holds 32-bit LAS X codes from:
- sUAS Structure-from-Motion (`opentopography_ca21_bunds_sfm_metashape_laz_x_i32`);
- UAV lidar (`opentopography_eaton_postfire_zenmuse_l2_uav_laz_x_i32`);
- Geiger-mode airborne lidar (`usgs_3dep_nc_geiger_laz_x_i32`).

The satellite platform, the rational-function-model orientation and the ERDAS export orders make the bytes measurably different (Strict v2 OK).

There are two primary series, one per ERDAS export variant. The header LAS version separates them:
- **LAS 1.3** (9 samples): the point walk follows image columns. Y steps are about 0.52 m and X moves by millimetre jitter.
- **LAS 1.2** (11 samples): points of small, roughly 50 m neighbourhoods are written in jumbled order, with large repeated X steps.

The Changma site contributes files to both series, from the same imagery and the same ERDAS 2020 software, so the split is not a site proxy.

## Source and rights

- Bucket: anonymous MinIO `https://opentopography.s3.sdsc.edu/dataspace/<OTDS id>/pointcloud/`.
- The bucket ETags are placeholders, so `sources.tsv` pins per file:
  - header-block SHA-256 and chunk-table SHA-256;
  - header facts;
  - the 40 leading chunk sizes.

| DataSpace id | DOI | Site | Files |
|---|---|---|---|
| OTDS.082023.32646.1 | 10.5069/G9SJ1HSG | Changma, China, 2015 | 5 |
| OTDS.082023.32643.6 | 10.5069/G9J101D1 | Karakudzhur, Kyrgyzstan, 2018 | 3 |
| OTDS.082023.32643.7 | 10.5069/G98G8HXK | Naryn, Kyrgyzstan, 2018 | 2 |
| OTDS.082023.32643.5 | 10.5069/G9NS0S3M | At-Bashi, Kyrgyzstan, 2018 | 1 |
| OTDS.092023.32638.1 | 10.5069/G9H13076 | Salyan, Azerbaijan, 2021 | 8 |
| OTDS.102023.32649.1 | 10.5069/G93R0R3W | Weinan, China, 2013 | 1 |

- License: every DataCite record gives `rightsIdentifier = cc-by-4.0` ("Creative Commons Attribution 4.0 International", legalcode URI), with publisher OpenTopography, 2023. `download.sh` re-fetches all six records and checks rights and title on every run.
- Underlying imagery: acquired by Airbus Defence and Space. The derived point clouds are released by their authors under CC BY 4.0.
- Excluded on rights: `urji.laz`, whose DataCite rights are "Not Provided".

## Shape and conversion

- **Selection.** The rule is content-blind and works on headers: generating_software `ERDAS IMAGINE*`, X/Y scale exactly 0.001, PDRF 0/2, LAS 1.2/1.3, LASzip compressor 2 with fixed 50,000-point chunks. It came from a header scan of the whole bucket (`discover.sh`, `scripts/resolve_sources.py`).
  - 21 files pass.
  - `uzbek_merged.las` is excluded because it is sorted by X (a merge product).
  - ERDAS files at 1e-5, 1e-4 or 0.01 m scale and the Metashape drone files are listed in `excluded.tsv` as different lattices or different producers.
- **Natural record.** One delivered file, bounded to its chunk-aligned leading 2,000,000 points (40 LASzip chunks).
  - Whole files hold 42-283 M points (0.28-1.9 GB each), so a whole-file build would far exceed the cap.
  - The bounded leading prefix follows the accepted Eaton precedent.
  - Each prefix is 0.7-4.7 % of its file.
- **Download.** HTTP Range GETs (206 required) fetch 228,334,707 prefix bytes and 116,241 chunk-table bytes for the 20 files, plus six DataCite JSONs. `kz_east_utm.laz`'s trailing LASindex EVLR is not fetched.
- **Decode.**
  - The repository decoder `tools/laz/laszip.py` (`decode_pointwise_chunk`) decodes each chunk.
  - Every chunk must consume exactly its chunk-table byte length and yield 50,000 points.
  - Bytes 0-3 of each record (the X field, first in both PDRF 0 and PDRF 2) are copied unchanged in stored order.
  - No scale, offset, sort or filtering is applied.
  - `samples.jsonl` records `x_scale` and `x_offset` as metadata.

## Accepted output

- Primary samples: 20. Values: 40,000,000. Bytes: 160,000,000. Every sample has exactly 2,000,000 int32 values.
- `satstereo_erdas_las13_x_code_i32`: 9 samples, 72,000,000 bytes.
  - Files: changma2-5, kz_east, kz_mid_merge, kz_west, naryn_east, naryn_west.
  - Median |dX| 356-2,478 codes; most frequent steps ±4..±27 codes; zlib ratio 1.73-1.99.
- `satstereo_erdas_las12_x_code_i32`: 11 samples, 88,000,000 bytes.
  - Files: 8 from Salyan, plus changma16, 78442_points (Weinan) and at-bashi_5148 (the only PDRF 0 file).
  - Median |dX| 12,515-17,370 codes; zlib ratio 1.46-1.49.
- Code range over all samples: -10,759,057 to 10,172,115.
- Distinct codes per sample: 501,700-1,503,762. Largest one-code share: 0.000010.
- Share of non-decreasing steps: 0.494-0.605.
- Strict v2 (driver):

  | Series | Verdict | best_bf | gap | Nearest family | fdist | d_bf | c_top3 | Nearest gap |
  |---|---|---|---|---|---|---|---|---|
  | LAS 1.3 | OK | 2.523 | +0.1 % | OOI RCA OptaSense DAS unwrapped phase i32 | 0.389 | 0.046 | 0.046 | -14.24 % |
  | LAS 1.2 | OK | 2.427 | -0.25 % | tr_train open_buildings_geometry_f32 | 0.285 | 0.199 | — | — |

  The LAS 1.3 neighbour is within 5 % on compression, but it is not a clone: the gaps are incompatible and the fdist is far above 0.15. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Caveats

- The Salyan DataCite abstract says "derived via Agisoft Metashape", but all 8 Salyan headers say `ERDAS IMAGINE 2020`. Their VLR layout (LASF_Spec record 4 plus GeoTIFF keys plus LASzip) and order statistics are the same as the ERDAS-attributed LAS 1.2 files from other sites. On the bytes they are one regime, and the README documents the discrepancy.
- 8 of the 11 LAS 1.2 samples come from the single Salyan site. Their easting extents are disjoint and they share no delta windows.
- The source offers no more same-lattice ERDAS files with usable rights, so 9 and 11 samples per series sit at the "acceptable when sources are limited" level.
- The LAS 1.2 exports contain upstream exact-duplicate XYZ points (0.09-5.8 % in 200k-point probes). They are kept as delivered.
- The manifest says `novelty_kind = "new_source"`. The judge records `new_content_same_modality`, because three accepted recipes already hold 32-bit LAS X codes.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings (20 samples, 40 M values, 160 MB, median 2 M values, width 32).
- `bash staging/<id>/verify.sh`, run by the judge: passed in 29 s.
  - It decodes again on its own sparse-file path through `laszip.read_header`, `read_chunk_table` and `iter_chunks`.
  - It byte-compares all 20 samples.
  - It checks header X bounds, the sort guard, index sha256/min/max and manifest totals.
- build_x.py and verify_x.py read only `.data/downloads/<id>/prefixes|tails`. On-disk downloads are 228.5 MB, matching the pinned totals.
- Byte inspection (stdlib `array`/`struct`, scripts in `/tmp/autocollect/<id>/`):
  - Ranges, distinct counts, top delta values and zlib ratios for all 20 samples.
  - X/Y/Z decode of the first chunk of 5 files, confirming the two point-order regimes.
  - Exact-XYZ duplicate rate on 200k-point probes.
  - Cross-sample 6-step delta-window overlap: 0 for every pair, so no hidden duplicates between the Salyan halves or the sites.
- Rights: opened all six DataCite JSONs; each is cc-by-4.0, and the abstracts name Pléiades + ERDAS LPS (Salyan says Metashape, as noted). No credentials in any script.
- Novelty:
  - `novelty.py --terms` matched nothing else.
  - `--type/--instrument/--archive` gave one same-type family (CA21 Bunds SfM X).
  - `novelty.py --url` crashed with "Invalid IPv6 URL" on a corpus-side URL (a tooling bug). Grepping datasets/staging/registry/ledger for the DOIs and OTDS prefixes found no overlap.
