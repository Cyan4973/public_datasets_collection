# NREL WIND Toolkit Vietnam 2016: hourly 100 m wind speed (native uint16)

One sample = one WIND Toolkit 2-km grid site's complete 2016 hourly series of
wind speed at 100 m above ground: 8,784 raw little-endian uint16 values in
units of 0.01 m/s, exactly as stored in `/windspeed_100m` of NREL's
`wtk_vietnam_2016.h5` (scale_factor 100, fill 65535). No scaling is applied.

- Source: AWS Open Data bucket `nrel-pds-wtk`,
  `https://nrel-pds-wtk.s3.amazonaws.com/vietnam/wtk_vietnam_2016.h5`
  (664,086,414,728 B, ETag `"2478e337871215af2e7ad57fc433144a-9896"`,
  last modified 2020-11-13).
- License: CC BY 3.0 US, per the registry entry
  `awslabs/open-data-registry/datasets/nrel-pds-wtk.yaml`
  ("License: Creative Commons Attribution 3.0 United States License").
  Attribute NREL / WIND Toolkit (Draxl et al. 2015).
- Model: WRF mesoscale wind-resource simulation, 2 km, hourly, Vietnam domain
  (1,037,610 sites).

## Selection

The selection is a sparse lattice fixed by delivered order only. It never
looks at values:

- site-chunk columns `c_i = floor((2i+1)*1394/64)`, `i = 0..31`
  (21, 65, 108, ..., 1328, 1372) of the 1394 full 744-site chunk columns (the
  partial 1395th column is never used);
- every 4th site of each column, in-chunk offsets `s = 2 + 4j`,
  `j = 0..185` (186 sites), so `gid = 744c + s`;
- 32 x 186 = 5,952 sites, all 8,784 hours; 224 chunks (448 MB).

The gid order runs along meridians, so each column is a north-south run of
cells along one meridian, sometimes wrapping onto the next one. Taking every
4th cell spaces the selected sites about 7.7 to 7.9 km apart along the run,
instead of 2 km. The 32 runs sit about 0.54 degrees of longitude apart, from
97.4 to 114.1 E, between 6.48 and 25.62 N. They cross land (Myanmar,
Thailand, Laos, Cambodia, Vietnam, southern China) and sea (Andaman Sea,
Gulf of Thailand, Gulf of Tonkin, South China Sea).

Why this design: the first build took all 744 adjacent 2-km cells of 8
columns. The judge measured a correlation of r = 0.982 between adjacent
sites (0.888 for their hourly increments), so each run was mostly
near-duplicates of one regime. The lattice keeps the same output size
(5,952 x 17,568 B) but spreads the sites over 4x as many meridians, with 4x
the spacing along each run. This follows the sparse-lattice design of the
same-archive NSRDB precedent.

## How the bytes are fetched

The file is 664 GB, so `download.sh` never sends an open-ended GET. Every
request is a closed byte range with `If-Match` pinned to the ETag, done with
`curl --parallel` and stall-based `--speed-limit/--speed-time` with retries.
A `.part` file is committed only when its length is exact, and re-runs
resume from the range cache.

`scripts/h5range.py` (copied from the accepted
`nrel_nsrdb_vietnam_2016_hourly_ghi_i16` recipe, plus a new
`chunk_index_pruned`) parses the needed HDF5 subset from the cache and raises
`Need` for missing 4 KiB metadata blocks. The chunk B-tree (3 levels, about 57
chunks per leaf node) is walked only into subtrees whose key interval
`[key_i, key_i+1)` contains a wanted origin. A wrong rule could only lose
chunks, which is fatal; it could never produce a wrong address. For this
selection, the walk touches 175 nodes. All metadata, including the
coordinate slices and /time_index, comes to about 2.2 MB in 4 KiB blocks,
against about 13 MB for the full chunk index.

The chunk list (t0, s0, addr, size) is pinned by sha256. `/coordinates` is
chunked ([249996, 2] float32), so only the 5,952-byte slices covering each
selected column's 744 gids are read (about 190 KB). Expected download: about
450 MB (224 x 1,999,872 B = 447,971,328 B of chunks plus about 2.2 MB of
metadata).

## Build and verify

`build.py` reads each column's 7 chunks (`[1344, 744]` uint16 C-order), takes
column `s` for rows `0..n-1` (n = 720 in the last chunk, whose rows
720..1343 must be zero), concatenates the parts, and writes
`samples/<id>/windspeed_100m_u16/gid_<gid:07d>.bin`.

Missing-value policy: a site with any 65535 or a constant series is excluded
and listed in `filtered/<id>/build_stats.json` / `sites.tsv`. None are
expected: a probe found no fill in the probed chunks.

`verify.py` re-walks the B-tree with an independent minimal walker from the
pinned roots and re-extracts every value with `struct`. It re-applies the
policy both ways and checks plausibility (max <= 10000, i.e. 100 m/s), at
least 100 distinct values, a mode fraction <= 0.2, coordinates inside the
domain, no duplicate samples, and the manifest totals.

Latitude, longitude and gid appear only as index metadata. No auxiliary
series are emitted.

## Self-tests

`scripts/selftest.py` (run first by `download.sh`) builds synthetic HDF5
files with `scripts/synth_h5.py`: a uint16 dataset, chunked coordinates and a
3-level B-tree stored out of order. It checks:

- the pruned walk equals the full walk and reads less;
- addresses and extraction match ground truth, including straddling
  coordinate slices and the cropped edge chunk;
- the scale, fill, dims, zero-tail and truncated-range errors are rejected,
  and fill-valued sites are excluded.

During authoring, a one-column variant of the final code (column 21, all
744 sites, 7 real chunks, 14.4 MB) ran download, build and verify end to end
against the real file, in /tmp. It passed with values 0-25.56 m/s, no fill,
no constant sites, and a zero tail in the edge chunk.

## Caveats

- This is WRF model output, not a measurement. The series are smooth and
  autocorrelated: per-site zlib ratio about 1.3 in the scout's probe.
- Mesoscale wind fields are spatially smooth, so sites about 8 km apart in
  one run are still correlated. The lattice reduces near-duplication but
  does not make the 5,952 samples independent. Sites in different runs are
  at least 0.54 degrees (about 55 to 60 km) apart and much less alike.
