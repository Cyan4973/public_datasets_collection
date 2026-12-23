# MOSAiC Riegl VZ-1000 TLS native LAS Z codes int32 development

## Outcome

Accepted `arcticdata_mosaic_riegl_vz1000_tls_z_i32`. It holds the native little-endian int32 LAS Z record codes (0.25 mm per code, relative to each scan's header Z offset) from 42 Riegl VZ-1000 terrestrial single scans of drifting MOSAiC sea ice.

This is the corpus's first terrestrial (tripod) laser-scanner coordinate family. The existing 32-bit LAS coordinate families are all airborne: `swisstopo_swisssurface3d_alps_las_z_i32`, `noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32` and `usgs_3dep_nc_geiger_laz_x_i32`.

The archive is already in the corpus through `arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16`, but that recipe holds a different field (RIEGL Reflectance) taken from different files. Because LAS Z codes already exist at 32 bits, the novelty is labelled `new_content_same_modality`. Strict v2 measures OK.

## Source and rights

- **Source:** NSF Arctic Data Center, *High-Resolution Repeat Topography of Drifting Ice Floes in the Arctic Ocean from Terrestrial Laser Scanning Collected on the MOSAiC Expedition* (Clemens-Sewall, Polashenski et al., 2022), doi:10.18739/A20863712.
  - Files: `https://arcticdata.io/data/10.18739/A20863712/mosaic_lidar_archive/{Snow1,ROV,met}/<project>.RiSCAN/lasfiles/ScanPosNNN - SINGLESCANS - YYMMDD_HHMMSS.las`.
- **License:** CC0 1.0. The EML `intellectualRights` (packageId `urn:uuid:830b7655-5ade-45cf-8816-a00798802802`) reads: "This work is dedicated to the public domain under the Creative Commons Universal 1.0 Public Domain Dedication."
- **Coverage:** the EML points to the data directory and defines the `ScanPosXXX - SINGLESCANS - XXXXXX_XXXXXX.las` entity, with an x, y, z elevation attribute in metres. The dedication therefore covers the exact objects.
- **License check in `download.sh`:** it re-fetches the EML and refuses to proceed if the dedication text disappears.
- **Access:** anonymous HTTPS with byte ranges. Every 206 response is checked against the pinned ETag, the total size and the Content-Range start.

## Shape and conversion

- **Scope:** the archive holds 48 RiSCAN projects with 306 single-scan LAS 1.4 files.
  - The 4 single-scan projects are skipped, because their only scan is a source of the reflectance recipe.
  - The byte-identical ROV copies of `mosaic_01_060220` and `mosaic_01b_061219` are dropped.
  - One scan is kept per remaining project, the highest ScanPos. All 42 are `highest`; no fallback was needed.
  - None of these 42 files is a source of the reflectance recipe, which used the lowest ScanPos. URL, timestamp and header digest are all disjoint.
- **Local files:** each is the 1,060-byte header and VLRs plus the first 1,000,000 34-byte records (34,001,060 bytes), fetched with one HTTP range request.
  - The scans have 10.2-22.8 M points each.
  - Records are the 28-byte PDRF-1 core plus the three int16 RIEGL extra bytes: Amplitude, Reflectance and Deviation.
- **Extraction:** bytes 8-11 (Z) of every record are copied unchanged as little-endian int32, in delivered order. No scale or offset is applied, and nothing is filtered, clipped or reordered.
- **Record order:** delivered order is the RiSCAN/RDB spatial-index order: a few coarse overview nodes first, then fine spatial blocks. Each sample is a rule-7 bounded subset of one natural record (one single scan), the same policy as the accepted sibling.
- **Not emitted:** X, Y, intensity, flags, GPS time and the extra bytes. The per-scan Z offset and scale go into `sources.tsv` and the index as provenance only.
- **Missing values:** LAS Z has no no-data value, and every record is kept. Build and verify treat these as fatal:
  - a constant sample
  - a sample with fewer than 1,000 distinct values
  - a single value filling more than 20% of a sample
  - a Z code outside the header Z bounds

## Accepted output

- **Primary series:** `mosaic_tls_z_i32` (int32, little-endian)
- **Samples:** 42 (20 Snow1, 21 ROV, 1 met), 2019-10-18..2020-05-09
- **Values per sample:** 1,000,000
- **Primary values:** 42,000,000
- **Primary bytes:** 168,000,000
- **Pinned download:** 1,428,044,520 prefix bytes, plus the 327,964-byte EML
- **Value range:** −401,729..401,729 overall.
  - Per-sample span is 21,071-803,458 codes, and all 42 samples leave the int16 range.
  - Each sample has 9,156-115,616 distinct values, and the most common value fills ≤0.154% of a sample.
- **Aggregate decoded SHA-256** (samples concatenated in index order): `061e0e6aebbdaf81bd8fee82bb0486a108ebfef725bb223d5483e328f71a249c`
- **Strict v2:** OK. best_bf 4.312 (top op `zl.range_pack`), production geomean 4.170, gap −0.07%.
  - Nearest family: `tr_train:census_pums_personal_income_i32` (fdist 0.384, d_bf 0.134, c_top3 0.399).
  - Next nearest: `ourairports_elevation_ft` (0.448), SDO AIA synoptic pixels i32 (0.520) and `geonames_dem_i32` (0.531).
  - No LAS Z family is among the 10 nearest.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Mechanics:** `gate.py` PASS, no warnings.
- **Reproducibility:**
  - I ran `verify.sh` myself. It passed: `verify=ok samples=42 values=42000000 bytes=168000000 beyond_int16=42/42`.
  - The verifier is independent: its own header/VLR parser and `struct.iter_unpack` over the full record, with every value compared.
  - `build.sh` reads only local prefixes.
  - The sha256 of `download.sh` matches the driver's recorded `download_sha`. Only `sources.tsv` changed after the download (`prefix_sha256` filled in), and verify enforces all 42 digests.
- **Field identity:** I parsed raw prefixes with `struct`. In 4 scans, X min and Y min equal the header bounds exactly, and Z stays inside its header bounds. So the field at offsets 0, 4 and 8 is as claimed.
- **Distribution:**
  - Each sample's min and max occur exactly once, at varied record positions, so they are not sentinels.
  - The exactly symmetric spans (for example ±45,769 and ±401,729) come from RiSCAN's offset being the midpoint of the whole scan's Z extent, with the overview nodes holding the extremes.
  - Median |ΔZ| is 9-51 codes per sample.
  - zlib ratio is 2.04-2.66.
  - No sample is duplicated: all sha256 values, timestamps and header digests are distinct.
  - One scan (`rov_02_090520`) has sparse returns down to −140 m, inside its header bounds. These are native instrument returns and were left verbatim.
- **Record order:** confirmed spatial-index order. The first 1,000-record chunk covers 150-430 m horizontally, and the chunk at record 999,000 covers 1.5-4 m. GPS time is non-monotonic (40-49% non-decreasing steps).
- **Rights:** I read the EML myself (sha256 matches the manifest). It carries the CC0 text, points to the data directory, and defines the LAS entity with X/Y/Z attributes. No credential patterns appear in any script.
- **Novelty:**
  - `novelty.py --url` still crashes with "Invalid IPv6 URL" on another recipe's URL, so I ran terms only and grepped by hand. The DOI matches only the reflectance sibling.
  - `--type/--instrument/--archive` shows the same instrument line and archive only for that 16-bit Reflectance recipe.
  - The 32-bit LAS Z/X families are airborne and measured distant by Strict v2.
- **Volume:**
  - The 42 samples are the full unique multi-scan project population.
  - The 168 MB kept exceeds the downstream ~100 MB target.
  - The 8.5:1 download ratio follows from interleaved 34-byte LAS records, with no leaner native-width source; the archive's npy copies are processed float64.
- **Minor note (not blocking):** the README sentence on code spans ("3·10^4 to 1.4·10^5 … in the 3 probed scans") predates the full build. The realized spans are 21k-803k, as the build stats and this report record.
