# PATMOS-x v05r03 NOAA-19 ascending: native int8 naive-Bayesian `cloud_probability` grids (weekly, 2015)

## What is collected

`cloud_probability` is the per-pixel posterior probability that an AVHRR/3
pixel is cloudy. It comes from the naive Bayesian cloud mask of the
PATMOS-x/CLAVR-x processing (NOAA Climate Data Record "AVHRR Pathfinder
Atmospheres - Extended", version 5.3 / v05r03, NOAA/NESDIS and UW-Madison
CIMSS, archived at NOAA NCEI). The source stores it as signed 8-bit codes:
`scale_factor` 1/254, `add_offset` 0.5 (-127 means 0.0 and 127 means 1.0),
`valid_range` -127..127, and `_FillValue` -128.

One sample is the complete variable of one daily L2b granule: the NOAA-19
ascending-node orbits of one UTC day, composited onto the global 0.1° grid.
That is 1800 × 3600 = 6,480,000 int8 values, row-major (latitude,
longitude) in stored order, written unchanged. The fill value -128 stays in
place.

- Series: `cloud_probability_i8` (primary, native_numeric, int8)
- Natural record: one PATMOS-x L2b daily granule (one platform, one node)
- Scope: 53 granules, every 7th day of 2015 from 2015-01-01 to 2015-12-31
  (`sources.tsv`)
- Size: 53 × 6,480,000 = 343,440,000 bytes primary. About 200 MB is
  downloaded (about 3.78 MB per granule, out of 183–189 MB whole files).

The values are strongly bimodal. In probes, code 126 covers 46–50% of a grid,
codes -127..-121 cover about 24%, and noisy intermediate codes sit at cloud
edges. All 256 codes occur; fill is 0.1–0.3%. xz compresses a grid to about
0.35 and zlib-9 to about 0.39.

## Homogeneity

The recipe uses one platform (NOAA-19 AVHRR/3), one orbital node (ascending,
daytime afternoon overpass), one product version (v05r03, all files created
2017-06-03), one year, and one variable on a fixed grid. Descending-node
granules are excluded because at night the classifier runs IR-only, which is
a different regime. Other platforms are excluded too. check/build/verify
require `platform = NOAA-19`, `DATA_NODE = asc` and `product_version = v05r03`
in every file.

## Acquisition: byte ranges only (`download.sh`)

The NCEI server supports `Accept-Ranges: bytes`, and its ETags are stable
across the load-balanced backends (checked 2026-12-20). For each granule:

1. HEAD: Content-Length and ETag must match the pins in `sources.tsv`.
2. `scripts/patmosx_cp.py plan` reads the ranges already on disk and prints
   the next ranges to fetch. Python does no network I/O. In practice there
   are three rounds:
   - bytes [0, 1 MiB): superblock v2, root group, dense link and attribute
     heaps, and the `cloud_probability` object header (all near offset
     35–200 KB);
   - 8 KiB at the version-1 chunk B-tree node (about 36–41 MB into the file);
   - the 50 chunks, merged into contiguous runs (two runs, about 2.7 MB).

   curl fetches each range with `-r`, `If-Range: "<pinned ETag>"` and
   `--max-filesize`. Only HTTP 206 with exactly the requested length is
   accepted. The range is stored as `<name>.ranges/<start>-<end>.bin`.
3. `scripts/patmosx_cp.py check` runs the full decode and all checks.

The ranges are pasted into a zero-filled image of the pinned file size.
`CoveredH5`, an h5lite subclass, refuses any read of an unfetched byte:
signatures, checksummed blocks, heap blocks, global heap collections, B-tree
nodes and chunk bytes. Zero padding therefore can never be decoded as data.
HDF5 metadata blocks are lookup3-checksummed and each chunk is
Adler-32-checked by zlib.

`discover.sh` (metadata only, one HEAD per file) regenerates `sources.tsv`.
The file names are explicit, so no directory listing is needed.

## Decode (`build.sh`, `scripts/build_cp.py`)

`h5lite.py` is copied unchanged from
`datasets/ncei_ghrsst_acspo_g16_abi_l2p_dt_analysis_i8/scripts/`. For each
granule:

1. Resolve root link `cloud_probability` and check the dataset:
   `(1,1800,3600)`, LE signed int8, chunks `(1,361,361,1)`, shuffle(1) +
   deflate, the attributes above, and the global attributes.
2. Walk the v1 B-tree and require exactly 50 non-overlapping chunks at the
   5 × 10 tile offsets.
3. Inflate each chunk unless its filter mask skips deflate. Shuffle on 1-byte
   elements is the identity. Each chunk must be exactly 130,321 bytes.
4. Paste the tiles and clip the edge tiles: 1800 = 4×361 + 356 rows and
   3600 = 9×361 + 351 columns.
5. Write `samples/<id>/cloud_probability_i8/cloud_probability_<YYYYMMDD>.bin`
   and one index row with fill, top-code share, distinct codes and sha256.

Missing-value policy, identical in build and verify: -128 is kept. A grid is
fatal if it is more than 50% fill, if any single code covers 80% or more of
it (or of the whole series), if it has fewer than 200 distinct codes, or if
its valid range is narrower than -120..120.

## Verification (`verify.sh`, `scripts/verify_cp.py`)

verify re-derives every sample along an independent path. It resolves the
variable through the creation-order link index and re-assembles the grid row
by row from tile slices. It then byte-compares the result with the sample
file, recomputes every statistic from the stored bytes, and checks:

- the index fields and the sample file set;
- duplicate hashes;
- the degeneracy policy;
- the manifest `sample_count` and `total_size_bytes`.

A synthetic self-test runs before download, build and verify. It covers
coverage enforcement, conflicting overlaps, range merging, edge-tile
clipping, filter masks, and a two-level B-tree with partially fetched
nodes.

## License

The data is NOAA Climate Data Record program output, a U.S. Government work.
Every granule's global attribute `license` reads "No constraints on data
access or use.", and the recipe requires that exact string. The NCEI ISO
record `gov.noaa.ncdc:C00837` has only a citation request (DOI
10.7289/V56W982J, plus the BAMS 2014 paper) and no-warranty disclaimers.
Please cite as given in `manifest.toml`.

## Caveats

- NCEI labels v5.3 "Version Superseded". The files remain archived and this
  recipe pins them for reproducibility.
- Weekly sampling: all 365 days would be 2.37 GB, above the 1 GB cap. Every
  7th day spreads the material over all seasons.
- Code 126, not 127, is the saturated "cloudy" code. It covers about half of
  every grid. This is a property of the source, not of the recipe.
