# Gipuzkoa b5m 2022 road mobile-mapping lidar int32 Z development

## Outcome

Accepted `gipuzkoa_b5m_mm2022_pegasus_trk_mls_laz_z_i32`. The output is the native signed int32 LAS Z record codes of 63 whole 100 m × 100 m LAZ tiles from the Diputación Foral de Gipuzkoa (b5m) 2022 road mobile-mapping survey. The survey was flown with a Leica Pegasus TRK vehicle-borne mobile laser scanner in August 2022 and is stored with ETRS89 ellipsoidal heights.

This is the first vehicle-borne mobile laser scanning (MLS) coordinate family in the 32-bit corpus. Existing LAS Z int32 families cover airborne alpine ALS (`swisstopo_swisssurface3d_alps_las_z_i32`), airborne topobathy (`noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32`) and terrestrial scanning (`arcticdata_mosaic_riegl_vz1000_tls_z_i32`). The quantity is the same (a LAS Z code), so the novelty is a new platform regime within an existing modality. MLS road scenes combine a dense road surface with vertical facades, poles and vegetation. Repair cycle 1 corrected the rights evidence only; the data pipeline did not change.

## Source and rights

- Source: https://b5m.gipuzkoa.eus/lidar/2022/22_mo/ (Apache listing: 100 one-kilometre sheet zips, 20.93 GB, 884 LAZ members), anonymous HTTPS with byte ranges.
- Download: 63 pinned zip-member spans totalling 627,592,095 bytes, inflating to 627,498,804 bytes of LAZ. Member, CRC32, sizes, span, point count and header Z bounds are pinned in `sources.tsv`.
- License: CC BY 4.0.
  - The GeoNetwork ISO 19139 series record `GFA.MM22` ("Road point cloud of Gipuzkoa 2022. Ellipsoidal height.") links the whole `22_mo/` folder. Its otherConstraints are "No limitations to public access", "No conditions apply to access and use" and "CC BY 4.0".
  - Each of the 63 selected sheets has its own record `GFA.MM22.<sheet>`, with the same constraints and an online resource equal to exactly `<sheet>_22_mo.zip`.
  - The b5m legal page states "All content of this website is licensed under a Creative Commons International (CC BY 4.0) license".
  - The "should not be used for any type of certificate" note is a fitness disclaimer, not a use restriction.
- `download.sh` fetches all 64 records and fails unless each carries its own title, the three constraint strings and its exact URL (series: 38,631 bytes; sheets: 2,438,727 bytes; SHA-256s in `records/records.tsv`).

## Shape and conversion

- Natural record: one delivered 100 m tile `<sheet><row><col>_22_mo.laz`, which is a member of its 1 km sheet zip.
- Selection (content-blind): from every sheet zip, take the first LAZ member by name whose compressed size is 5,000,000..15,000,000 bytes. 63 of the 100 zips have one. The band only bounds download and pure-Python decode time; it drops near-empty slivers and the very dense tiles.
- Decode: each span is checked against its local header, then inflated with zlib and checked against the pinned size and CRC32. The LAZ is decoded with the repository's `tools/laz/laszip.py`, which expects LAS 1.2, compressor 2, POINT10 + GPSTIME11 + RGB12 v2 and 50,000-point chunks.
- Payload: bytes 8..11 of every 34-byte PDRF-3 record (LAS Z, signed int32 LE), copied unchanged in stored point order. No scale, offset, sort or filter is applied. Height in m = Z × 0.001.
- Only the ellipsoidal folder `22_mo` is read; the orthometric `22_mo_RedNAP08` twin is excluded.
- X, Y, intensity, GPS time and RGB are not emitted.

## Accepted output

- Primary samples: 63 (one tile each, from 63 distinct sheet zips)
- Primary values: 99,477,372
- Primary bytes: 397,909,488
- Minimum / median / maximum sample: 586,804 / 1,537,581 / 2,619,391 values
- Code range: 46,572..674,272 (46.6..674.3 m ellipsoidal); per-tile height span 8.9..95.9 m
- Distinct codes per tile: 6,027..48,166 (median 23,103); largest single-value share 0.64 %
- All points are class 0 and return 1
- Aggregate SHA-256 of all samples concatenated in index order: `dd0c1593e99d246ef5425e54de92b9f0929c871e7def4ff91771e088cc4482d3`
- Strict v2: OK.
  - best_bf 5.00 (`zl.range_pack`), production gap -0.45 %, mode share 1.0 %.
  - Nearest family: EarthScope TA barometric counts (fdist 0.282, d_bf 0.112). `swisstopo_swisssurface3d_alps_las_z_i32` is at fdist 0.363.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings, and the manifest totals match the output.
- **Reproducibility:** I ran `verify.sh` myself and it PASSED in 44 s. It re-decodes all 63 tiles, re-extracts Z with `struct.iter_unpack('<8xi22x')`, byte-compares every sample and checks the index sha256/min/max. `build.sh` uses only local tiles, `sources.tsv` and `tools/laz`.
- **Bytes:** I inspected 5 samples with `array`/`struct`.
  - Codes lie within the index bounds.
  - Last decimal digits are uniform (about 10 % each), so the data really is mm-quantized.
  - Deltas are small and centred on zero (zero-delta share 4–13 %, H0 11.4–13.5 bits, delta entropy 6.1–8.5 bits).
  - Increasing and decreasing steps are balanced, so the order is not sorted.
  - Every per-sample SHA is distinct.
  - The top byte is zero but byte 2 is used. This is the native LAS width, the same as the swisstopo precedent, so the 32 bits are not hollow.
- **Rights:** I read the constraints in the downloaded `GFA.MM22.xml` and `GFA.MM22.QU60.xml`, and fetched the live b5m legal page, which states CC BY 4.0. I grepped all scripts for credentials and found none.
- **Novelty:**
  - `novelty.py --url b5m.gipuzkoa.eus`: no matches.
  - `--terms gipuzkoa b5m pegasus MM22 "mobile mapping"`: only unrelated term collisions, plus `virtual_shizuoka_fy2019_mms_las_intensity_u16` (16-bit MMS intensity, a different quantity).
  - `--type/--instrument/--archive`: 0 matches.
- **Homogeneity:** one campaign, sensor, processing chain, LAS layout, scale, Z offset and vertical datum, confirmed in `ingest_stats.json` and the per-tile header checks in `extract_member.py` and `build_z.py`.
- **Earlier repair:** the series and per-sheet record evidence requested in repair cycle 1 is present in `download.sh`, `manifest.toml` and `README.md`. The stale PR37 record is removed.
- **Minor:** the builder's summary line "one sample per 2×2 km sheet tile" is wrong. The recipe itself (manifest and README) correctly says 100 m tiles inside 1 km sheet zips, and the header extents confirm at most 100 m.
