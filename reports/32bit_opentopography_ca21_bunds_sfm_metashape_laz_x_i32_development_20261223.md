# OpenTopography CA21_Bunds SfM dense-cloud LAS X int32 development

## Outcome

Accepted `opentopography_ca21_bunds_sfm_metashape_laz_x_i32`. It holds the native LAS int32 X record codes of every point in the 40 whole 1-50 MB LAZ tiles of the OpenTopography CA21_Bunds survey: a dense point cloud built in Agisoft Metashape from sUAS photographs of the Southern San Andreas Fault, Painted Canyon to Bombay Beach.

The quantity is a quantized LAS easting code. The corpus already has this quantity from Geiger-mode airborne lidar (`usgs_3dep_nc_geiger_laz_x_i32`, mirrored downstream as `tr_ood:nc_geiger_anson_2016_x_i32`). Here it comes from a different generation process: passive-camera structure-from-motion with multi-view-stereo depth maps, so points are ordered patch by patch from depth maps rather than in scanline order. Novelty kind: `new_content_same_modality`. No 32-bit photogrammetric point-coordinate family existed before. `megascenes_colmap_sfm_point_xyz_f64` is a sparse COLMAP reconstruction stored as float64, a different width and representation.

## Source and rights

- Source: the anonymous OpenTopography MinIO bucket `https://opentopography.s3.sdsc.edu/pc-bulk/CA21_Bunds/`.
  - Listing of 2026-12-23: 509 keys, 254 `.laz` tiles, 96,652,214,118 bytes, all LastModified 2021-09-03.
  - The bucket's ETags are all-zero placeholders, so there is no server checksum.
- Selection: content-blind. Every `.laz` key of 1,000,000-50,000,000 bytes, which is all 40 tiles in that band (624,864,998 bytes). They are pinned in `sources.tsv` by size, LastModified, header point count, X offset and X min/max, and `download.sh` records a SHA-256 per tile.
- Survey (DataCite): 15,773 sUAS photographs taken 2020-02-15 to 2020-02-18, about 40 km of strike, 8.2 × 10^9 points. CRS is EPSG:32611 (UTM 11N), ITRF2014 epoch 2020.1, ellipsoid heights.
- License: CC BY 4.0.
  - DataCite record for doi:10.5069/G94M92RG: rightsList "Creative Commons Attribution 4.0 International", rightsIdentifier `cc-by-4.0` (SPDX), rightsUri `https://creativecommons.org/licenses/by/4.0/legalcode`.
  - The record lists the point cloud (`OTLAS.092021.32611.1`) as HasPart.
  - `download.sh` re-fetches this record and requires both the rights identifier and the title.

## Shape and conversion

- One natural record is one delivered LAZ tile, and one sample is the full X code array of its points in stored order.
- Format: LAS 1.2 with compressed PDRF 2 and 3 extra bytes (29-byte records), LASzip compressor 2 (POINT10 v2 + RGB12 v2 + BYTE v2), scale 0.001, generating software "Agisoft Metashape".
- Decoding uses the repository's `tools/laz/laszip.py`, imported rather than copied.
- Bytes 0-3 of every record are copied unchanged as little-endian int32, with no scale, offset, sort or filter.
- Easting (m) = code × 0.001 + the tile's header X offset. Offsets are whole kilometres (589000-617000) and are recorded in `samples.jsonl` as metadata.
- Each tile is checked against its header: decoded point count, the 5 points-by-return counts, and X/Y/Z bounds.
- Only X is emitted; Y, Z and RGB are excluded.
- Scope caveat, documented in the README: the 1-50 MB band is mostly edge or partial tiles. It covers about 0.6 % of the survey's points, spread along the whole strike (tile columns 0-57).

## Accepted output

- Series: `ca21_sfm_x_code_i32` (primary, native_numeric, int32 LE)
- Samples: 40
- Primary values: 52,792,775
- Primary bytes: 211,171,100
- Minimum sample: 106,904 values (`ellhts-45-11`)
- Median sample: 1,043,089.5 values
- Maximum sample: 4,101,181 values (`ellhts-55-2`)
- Code range: 88,284 to 1,095,245 (17-21 bits; top byte always 0)
- Largest single-value share in any tile: 0.000267; mean run length about 1.0
- Aggregate SHA-256 of the samples concatenated in path order: `0eb5e25eb56bde47b8e395172571116eeed0b44a45d2fb42a695b60054d44c82`
- Strict v2: **OK**
  - Own best_bf 2.728, top op `zl.delta_int`, production gap -3.87 %.
  - Nearest neighbour `tr_ood:nc_geiger_anson_2016_x_i32`: fdist 0.1166, d_bf 0.118, c_top3 0.29, gap -0.26 %. Not a clone.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `tools/autocollect/gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself (exit 0). It re-decodes every tile independently, extracts X with `struct`, byte-compares every sample, and checks the header bounds for every code, the index sha256/min/max and the manifest totals.
- **Build is local-only:** `build.sh`/`build_x.py` make no network calls. No credentials appear in any script.
- **Bytes:** I inspected 6 tiles with stdlib `array`/`struct` and read the ingest stats for all 40. Each tile is a local patch about 20-260 m wide in X.
  - Steps between neighbouring points: median about 0.9 m, p99 about 3.9 m, with lattice peaks at ±190/381/399/970 mm.
  - Zero steps are about 0.05 %, and all 40 sha256 differ.
  - Every value's top byte is 0, and byte 2 takes 1-3 values per tile. This is the same native-width profile as the accepted LAS X/Z int32 recipes, and the codes exceed the u16 range.
  - All tiles are first-return only, as expected for SfM. The bytes are genuine, non-degenerate coordinates.
- **Rights:** I read the DataCite JSON that `download.sh` saved. It states CC BY 4.0 for this exact dataset DOI, and the point cloud is listed as HasPart.
- **Novelty:** `novelty.py` crashed on a malformed URL elsewhere in the corpus, so I ran it through a `/tmp` wrapper that skips unparseable URLs.
  - URL and term matches show only the rejected CA21 RGB u8 attempt (a different field and width, never ingested) and an unrelated OpenTopography geomorphon u8.
  - The type, instrument and archive queries return 0 matches.
  - The same-modality Geiger X family is acknowledged and measured as not compression-equivalent.
- **Homogeneity:** one survey, one Metashape run, one CRS, one scale, one point format and one field. Only the whole-km tile offset varies.
- **Volume:** 211 MB, 40 natural tiles. The remaining 214 interior tiles are 52 MB-1.3 GB each and would quickly reach the 1 GB cap. The content-blind band is a reasonable bounded population above the ~20-sample guidance.
