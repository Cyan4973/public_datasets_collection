# NREL NSRDB Vietnam 2016: hourly global horizontal irradiance (native int16)

This recipe collects satellite-derived hourly global horizontal irradiance
(GHI, integer W/m2) from the NREL National Solar Radiation Database (NSRDB)
physical solar model, Vietnam domain, year 2016. Each sample is one NSRDB grid
site's complete 2016 series: 8784 hourly values, stored natively as int16.

## Source and license

- The object is `https://nrel-pds-nsrdb.s3.amazonaws.com/vietnam/vietnam_2016.h5`.
  It is the only object under `vietnam/`: 6,428,546,554 B, last modified
  2020-07-24, ETag `"77daa6ece26a5cfa7160c259ba130014-767"`. Access is public
  and anonymous, not requester-pays, and Range requests are supported.
- The license is CC BY 3.0 US. The AWS Open Data Registry entry
  `datasets/nrel-pds-nsrdb.yaml` says "License: Creative Commons Attribution
  3.0 United States License" and that the data were released to the public as
  part of the Department of Energy's Open Energy Data Initiative. Attribute
  NREL / NSRDB and cite Sengupta et al. (2018), RSER 89:51-60.

## File layout (probed by range, 2026-12-16)

The file is HDF5 with a v0 superblock. The root symbol table holds
`air_temperature`, `coordinates`, `dhi`, `dni`, `ghi`, `meta`, `time_index`
and `wind_speed`.

- `/ghi` has shape `[8784, 75361]` (time x site) and type int16 LE signed. It
  uses chunked layout v3 with chunk `[1344, 744]`, no filter pipeline (so each
  chunk is 1,999,872 B), and a version-1 chunk B-tree rooted at 3,572,655,762
  with 714 leaves (7 time x 102 site chunks). Its attributes are
  `scale_factor = 1` (int) and `unit = "W/m2"` (a variable-length string in a
  global heap).
- `/coordinates` is float32 `[75361, 2]` (latitude, longitude), stored
  contiguously at offset 2,187,178. The grid is 0.05 degrees, covering
  24.0 to 7.0 N (341 rows) by 100.0 to 111.0 E (221 columns). Gids are
  ordered longitude-major with latitude descending, so one 744-gid site chunk
  is a strip about 0.11 degrees of longitude wide spanning the full 17 degrees
  of latitude.
- `/time_index` holds 8784 fixed-length strings, hourly from
  `2016-01-01 00:00:00+00:00` to `2016-12-31 23:00:00+00:00` (UTC).

## Selection (fixed)

- **Site-chunk columns:** `c = 1 + 3i` for `i = 0..33`, i.e. 34 of the 101
  full 744-site columns, about 0.33 degrees of longitude apart. The partial
  102nd column (217 sites) is never used.
- **Sites within a column:** in-chunk offsets `3, 9, ..., 741` (stride 6, 124
  sites), i.e. 0.3 degrees of latitude apart. So `gid = 744c + 3 + 6k` (gids
  747 to 75141). The result is a roughly 0.3-degree lattice over the whole
  domain, land and sea. Neighbouring gids (one pixel apart) are strongly
  correlated, which is why the sites are thinned.
  - In a probed mid-year chunk, sites 6 gids apart still differ by about
    40 W/m2 mean absolute difference.
  - The same metric is about 20 W/m2 for adjacent pixels, so the kept series
    are not near-duplicates.
- **Time chunks:** all 7 are used. The last one (origin 8064) holds only
  `8784 - 6*1344 = 720` valid rows. Its rows 720..1343 are zero fill, which is
  verified and never emitted.
- **Variable:** GHI only. DNI, DHI, temperature and wind are deliberately not
  added as siblings.

Realized scope (built and verified 2026-12-16): 4,216 samples × 8784 values = 37,033,344 int16
values (74,066,688 bytes). The download is about 478 MB: 238 chunks of
1,999,872 B, plus about 1.9 MB of metadata, coordinates and time_index.

## Missing values and zeros

- `ghi` declares no fill value. The two probed chunks (1.5 M values) had no
  negative values (range 0 to 1047). The full built output has none either:
  its range is 0 to 1094 W/m2.
- Night hours are exact zeros, 51.06% of the built values. They are real and are
  kept.
- A site with any value below 0 or above 1500 W/m2, or with a constant
  series, is excluded entirely. Such sites are listed in
  `filtered/<id>/build_stats.json` and `sites.tsv`. `verify.sh` re-applies
  the rule in both directions. None were excluded in the build.

## Pipeline

- **`download.sh`**
  1. Runs `scripts/selftest.py`, which builds synthetic HDF5 files with the
     same structure as the real file (two-level chunk B-tree with leaves out
     of raster order, shuffled chunk allocation with gaps, partial time edge
     chunk, vlen `unit` attribute, decoy `dni` dataset). It checks
     B-tree-resolved chunk placement, selection and extraction against the
     ground truth, and checks that `scale_factor != 1`, wrong dims, a nonzero
     fill tail and truncated ranges are all rejected.
  2. Checks size and ETag with a HEAD request.
  3. Iterates `scripts/nsrdb_ghi.py need`, which walks the local range cache
     (`downloads/<id>/ranges/<offset>_<length>.bin`) and names the missing
     ranges: 64 KiB-aligned metadata blocks first, then the exact
     coordinates, time_index and chunk ranges. curl fetches them in parallel,
     each with retries, stall-based speed limits and `If-Match: <ETag>`.
     `commit` keeps only files whose length is exact.
  4. Finishes by validating the `ghi` header, the time span and the B-tree
     leaf count, checking the fill tail, and matching the pinned sha256 of
     the resolved chunk list
     (`e77c81226aca0d696409ac63018d638539165cc7b0299d79eefc30f8c223c232`).
- **`build.sh`** (local files only) re-resolves the plan from the cache,
  gathers each selected site's 8784 values across the 7 time chunks, applies
  the missing-value policy, and writes `samples/<id>/ghi_i16/gid_<gid>.bin`
  plus `index/<id>/samples.jsonl`. The index rows carry gid, latitude,
  longitude, min, max and zero fraction as auxiliary metadata.
- **`verify.sh`**
  - Re-walks the chunk B-tree with an independent minimal walker that starts
    at the pinned root.
  - Re-extracts every value element by element with `struct` and compares the
    bytes to the samples.
  - Checks the index fields, min/max, zero fraction (0.3 to 0.7), at least
    200 distinct values per site, zero GHI at local midnight (17 UTC) on
    every day, unique sample hashes, and the manifest totals.

## Novelty and caveats

- There is no other solar-irradiance family at 16 bits. The nearest local
  family is `oedi_inspire_agrivoltaic_ground_irradiance_f64`, which is
  SAM-simulated under-array ground irradiance from a different OEDI zarr
  product at 64 bits. `nasa_power_daily_solar_flux` (f64) is daily
  reanalysis flux.
- This is a modelled satellite-retrieval product, not a ground sensor. Values
  are integer W/m2 as distributed.
- Series are zero-heavy (about 51%) with diurnal arcs. That is distinctive,
  but it may sit near other zero-heavy diurnal 16-bit families in Strict v2.
- Neighbouring selected sites (6 gids apart) differ by 23 to 126 W/m2 mean
  absolute difference (median 34). They agree exactly on about 54% of hours,
  almost all of them shared night zeros. No two series are identical.
