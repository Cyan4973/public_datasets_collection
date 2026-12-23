# MOSAiC Riegl VZ-1000 TLS: native LAS Z record codes, int32 (0.25 mm)

**Source:** NSF Arctic Data Center, *High-Resolution Repeat Topography of
Drifting Ice Floes in the Arctic Ocean from Terrestrial Laser Scanning
Collected on the MOSAiC Expedition* (Clemens-Sewall, Polashenski et al., 2022),
doi:10.18739/A20863712.
**License:** CC0 1.0. EML `intellectualRights`: "This work is dedicated to the
public domain under the Creative Commons Universal 1.0 Public Domain
Dedication." `download.sh` re-fetches the EML and checks this text.

## Material

A Riegl VZ-1000 (1550 nm) terrestrial laser scanner on a tripod scanned the
snow-covered sea ice of a drifting MOSAiC floe from several positions per day
between 2019-10-18 and 2020-05-09. RiSCAN PRO exported every SingleScan as an
uncompressed LAS 1.4 file (`rdbconvert 1.4.1`, point format 1, 34-byte
records: the 28-byte PDRF-1 core plus three int16 RIEGL extra bytes).

This recipe emits only the **Z coordinate**, as the native LAS signed int32
record code (record bytes 8-11), unchanged:

- `Z_m = code * 0.00025 + Z_offset`. The scale is 0.00025 m on all three axes
  for every selected file (asserted). The per-scan `Z_offset` is the midpoint of
  the scan's Z extent, as RiSCAN wrote it. It goes into `sources.tsv` and the
  index as provenance only. It is never applied and never emitted as a series.
- Codes span about 3·10^4 to 1.4·10^5 per sample in the 3 probed scans. All 3
  probed samples leave the int16 range, so the values need the upper bytes.
- X and Y are the symmetric horizontal siblings and are not emitted. Intensity,
  flags, classification, GPS time and the RIEGL extra bytes are not emitted
  either.

## Novelty (honest ranking)

- **new_quantity / new_content_same_modality.** The archive is already in the
  corpus through `arcticdata_mosaic_riegl_vz1000_tls_reflectance_i16`
  (16-bit RIEGL Reflectance). That recipe used the lowest-ScanPos file of each
  project and explicitly left coordinates out.
- This recipe uses **different files**: the highest ScanPos of each multi-scan
  project. Single-scan projects are skipped, and fallback never goes down to
  the lowest ScanPos. `discover.sh`, `download.sh` and `verify.sh` assert that
  no URL here is in the reflectance recipe's `sources.tsv`. No source file is
  reused at another width.
- The corpus's 32-bit LAS coordinate families are all airborne:
  `swisstopo_swisssurface3d_alps_las_z_i32`,
  `noaa_ngs_usvi2019_topobathy_vq880gii_laz_z_i32` and
  `usgs_3dep_nc_geiger_laz_x_i32`. This is the first terrestrial
  (tripod TLS) coordinate family.
- Early Strict v2 run (2026-12-23) on 3 real 1M-record samples (Snow1
  030520 ScanPos004, ROV rov_250120 ScanPos011, met 040520 ScanPos002) through
  `strict_v2.py gate` on a scratch recipe:
  - verdict **STRONG**, nearest fdist 0.45 (an ECG-counts i32 family)
  - no LAS Z family among the 10 nearest
  - best_bf 4.00, gap −0.12%
- Full 42-sample Strict v2 run (build phase, 2026-12-23): verdict **OK**,
  no redundant series and no sibling clones. best_bf 4.31 (top op
  `zl.range_pack`), production geomean 4.17, gap −0.07%. The nearest families
  are `census_pums_personal_income_i32` (fdist 0.38), `ourairports_elevation_ft`
  (0.45), SDO AIA synoptic stored pixels i32 (0.52) and `geonames_dem_i32`
  (0.53). No LAS Z family is among the nearest. `gate.py` passes with no
  warnings.

## Scope and selection

- `mosaic_lidar_archive/` holds 48 RiSCAN projects (Snow1 20, ROV 24, RS 3,
  met 1) with 306 single-scan LAS files.
- The 4 single-scan projects (ROV `mosaic_rov_110320` and the three RS
  projects) are skipped. Their only scan is the reflectance recipe's file.
- **One scan per project: the highest ScanPos.** If its header fails
  validation, the next-highest is used and the reason goes into the
  `selection` column. On 2026-12-23 no fallback was needed: all 42 are
  `highest`.
- `mosaic_01_060220` and `mosaic_01b_061219` are byte-identical under `ROV/`
  and `Snow1/` (same timestamp, point count, size and header digest). The
  Snow1 copy is kept, which leaves **42 unique scans** (20 Snow1, 21 ROV,
  1 met) with distinct acquisition timestamps.
- `sources.tsv` pins, per scan:
  - URL, total size, ETag and Last-Modified
  - point count and creation date
  - Z scale, Z offset and header Z bounds
  - the sha256 of header and VLR bytes 0-1059
  - the prefix sha256, filled in from the first driver download (2026-12-23)
    and enforced from then on by `download.sh`, `build.sh` and `verify.sh`.
    A re-run of `discover.sh` writes this column empty again.
- `discover.sh` documents the resolution and re-runs it (listings plus a 2 KiB
  range GET per selected file).

### Bounded prefix (natural record: one terrestrial single scan)

Each sample is a **bounded prefix of one terrestrial single scan**: the first
1,000,000 delivered point records. A single HTTP range of 34,001,060 bytes
fetches them. That is 4-10% of a scan's 10.2-22.8 M points. Whole scans
total about 25 GB for these 42 files, and Z is only 4 of every 34 bytes.

The delivered order is the RiSCAN/RDB spatial-index (octree-like) export order,
not acquisition order. The sibling recipe's probes documented this, and the Z
runs confirm it: the first values jump by about 10^3 codes, and mid-prefix
neighbours differ by tens of codes. So a prefix is a few coarse overview nodes
followed by complete fine blocks from the first part of the spatial traversal.
It is a deterministic subset of one natural record, the same policy as the
accepted sibling recipe. It is not an azimuth sector, and the build does not
sort or reorder it.

## Output

- One series, `mosaic_tls_z_i32`: 42 samples × 1,000,000 int32 values =
  42,000,000 values, 168,000,000 bytes.
- Samples are written to
  `samples/<id>/mosaic_tls_z_i32/<YYMMDD_HHMMSS>_<site>_<project>_ScanPos<NNN>.z_i32.bin`.
  Value i is the Z code of delivered record i.
- The index adds:
  - min/max of the stored int32 values, distinct count, top-value fraction and
    sha256
  - selection and source provenance
  - `z_scale` and `z_offset` (provenance)

## Validation

- `download.sh`:
  - every range response is a 206 with the expected Content-Range start, the
    pinned total size and ETag, and exactly the requested byte count
  - an interrupted transfer resumes by appending sub-ranges
    (`--retry 10 --speed-limit 1024 --speed-time 120`, no `--max-time`;
    `-C -` cannot be combined with an explicit range end)
  - each completed prefix is fully validated:
    - LASF 1.4, PDRF 1, 34-byte records, offset 1060
    - scale 0.00025 on all axes, at least 1,000,000 points
    - rdbconvert/EXTRACTION, no EVLRs, the RIEGL extra-bytes layout
    - the pinned point count, date and header digest
    - sane GPS time and return bytes
    - every Z code inside the header Z bounds
- `build.sh` re-validates and extracts. A sample is fatal if it is constant,
  has fewer than 1,000 distinct values, or one value fills more than 20% of it.
  LAS Z has no no-data value; every record is kept verbatim.
- `verify.sh` is independent:
  - its own header parser, plus `struct.iter_unpack` over the whole record
    layout, with every value compared
  - digests, index stats from the stored int32 values, and manifest totals
  - Z codes inside the header bounds
  - one scan per project, and disjointness from the reflectance recipe
  - more than half of the samples outside the int16 range

## Running

```
bash staging/arcticdata_mosaic_riegl_vz1000_tls_z_i32/download.sh   # ~1.43 GB
bash staging/arcticdata_mosaic_riegl_vz1000_tls_z_i32/build.sh
bash staging/arcticdata_mosaic_riegl_vz1000_tls_z_i32/verify.sh
```

`DATA_DIR` (default `.data`) is honoured. Logs go to `$DATA_DIR/logs/<id>/`.
