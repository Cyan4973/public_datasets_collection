# NOAA STOFS-3D-Atlantic (SCHISM) hotstart vertical eddy viscosity dfv, float64

Native little-endian IEEE float64 **vertical eddy viscosity `dfv`** (m^2/s)
from the generic-length-scale (k-kl) turbulence closure of NOAA's operational
SCHISM-based STOFS-3D-Atlantic model. The values come from the daily t12z
hotstart (`restart.nc`) files in the public NODD bucket `noaa-nos-stofs3d-pds`.

- 48 samples, one per date: 2024-06-01 + 17·k days (k = 0..47). One date
  slips: there is no restart on 2025-11-10, so 2025-11-12 is used.
- Each sample holds 20,000 whole node profiles × 49 levels, which is 980,000
  doubles or 7,840,000 bytes. Storage is node-major with the level index
  fastest, and level 1 is the bottom.
- Total: 47,040,000 values, 376,320,000 bytes. The download is about
  380 MB of byte ranges.

## Source and license

- Bucket: `https://noaa-nos-stofs3d-pds.s3.amazonaws.com/` (anonymous, not
  requester-pays). Registry entry: <https://registry.opendata.aws/noaa-nos-stofs3d/>.
- License: the registry YAML
  (`awslabs/open-data-registry/datasets/noaa-nos-stofs3d.yaml`) says:
  *"NOAA data disseminated through NODD are open to the public and can be used
  as desired. ... NOAA requests attribution for the use or dissemination of
  unaltered NOAA data. However, it is not permissible to state or imply
  endorsement by or affiliation with NOAA."*

## Why the samples are bounded slabs

- The natural record is one daily restart's `dfv` field. It alone is
  2,926,236 × 49 × 8 = **1.147 GB**, more than the 1 GB recipe cap, inside a
  24.96 GB file. A bounded, coherent subset is required.
- Each sample is therefore one contiguous run of whole node profiles. A
  node's 49-level profile is never split, and no sample is assembled from
  several pieces.
- This is a cap-forced subset, not tiling. Exactly one slab is taken per
  date, and the slab positions are fixed in advance.

## Node selection rule (fixed, from mesh structure)

The mesh's node ordering is blocky:

- **Nodes ~20,084 to 520,000:** the leading offshore block. The restart's own
  `idry` flag is 0 (wet) at 99.9% of these nodes on both 2024-06-01 and
  2026-08-16.
- **The remaining ~2.4 M nodes:** coastal, estuarine and overland
  floodplain. Probe windows there show `dfv` at its 1e-6 floor for 60-100% of
  values, and some windows are entirely floor.
- **Whole mesh:** 37% of nodes are dry, and probes put the `dfv` floor share
  at about 59%.

The recipe takes slabs only from the offshore block. It uses 24 fixed
non-overlapping slots `node_start = 24,000 + 20,000·slot`, with
`slot = (5k) mod 24`. Each slot is used twice, about 408 days apart.

- This choice keeps one regime: wet, stratified water columns.
- It avoids fill-dominated samples. Probe floor share in this block was
  0-5%, and the most common value (0.00123961) holds 0-10%.
- It is not content cherry-picking of individual slabs. Every slab in the
  block is accepted, subject only to the fatal policy below.

## Decode

The restart is NetCDF4/HDF5 written by NCO 4.9.7 / netCDF 4.7.4 / HDF5 1.10.6.
Its structure:

- superblock v0, with a version-2 root object header;
- 27 root links held in dense storage: a fractal heap plus v2 B-tree indexes
  by name and by creation order;
- every variable stored with a version-3 **contiguous** layout and no filters.

`scripts/stofs3d_dfv.py` (pure stdlib, using the vendored `scripts/h5lite.py`
from the accepted STOFS-2D recipe) works in four steps:

1. Parses the first 64 KiB of each file. All metadata ends near byte 22,575.
   Every object-header, heap and B-tree checksum is verified.
2. Asserts the following for `dfv`:
   - shape (2926236, 49);
   - an exact IEEE binary64 little-endian datatype message;
   - a contiguous layout of 1,147,084,512 bytes that lies between `xl` and
     `dfh`;
   - the `node`/`nVert` dimension sizes;
   - superblock end-of-file equal to the pinned object size.
3. Computes the slab range `A + 392·n0 .. A + 392·(n0+20000) − 1`. The address
   `A` is read from the header every time and never hard-coded. It was
   20,374,425,147 on every probed file.
4. Copies the slab bytes unchanged.

## Integrity and policy

- `sources.tsv` is pinned by SHA-256. It records the date, key, size, multipart
  ETag, slot and node range for each object.
- `download.sh` fails if a fresh ListObjectsV2 shows a different key, size or
  ETag.
- Every range GET carries `If-Match: "<ETag>"` and must return HTTP 206. The
  body may not be larger than the requested range, and the file must reach its
  exact length.
- Values must be finite and lie in SCHISM's `[diffmin, diffmax] = [1e-6, 1.0]`,
  with no clipping.
- Each sample must be non-constant, with floor share ≤ 0.5, single-value
  share ≤ 0.5 and ≥ 10,000 distinct values. No two samples may be identical.
- `build.sh` and `verify.sh` apply the same policy through two separately
  written scans.
- `verify.sh` resolves `dfv` through the creation-order link index; build uses
  the name index. Verify compares every sample byte-for-byte with its slab and
  recomputes every index field and the manifest totals.
- `scripts/selftest.py` builds a synthetic dense-link HDF5 file and checks the
  positive path and 8 corrupted variants for each of the two link indexes,
  plus the value policy. It runs before download, build and verify.

## Excluded

- `q2`, `xl`, `dfh`, `dfq1`, `dfq2`: same geometry, sibling turbulence
  quantities. `dfh` is a near clone of `dfv`.
- The 22.66 GB earlier mesh (up to 2024-05-13) and the 26.03 GB later mesh
  (from 2026-08-17).
- Other cycles and products.

## Files

- `discover.sh`: documents how `sources.tsv` was derived, and regenerates it
  for diffing.
- `download.sh`, `build.sh`, `verify.sh`: support `DATA_DIR` (default
  `.data`) and write logs under `$DATA_DIR/logs/<id>/`.
- `scripts/stofs3d_dfv.py`, `scripts/h5lite.py`, `scripts/selftest.py`.
