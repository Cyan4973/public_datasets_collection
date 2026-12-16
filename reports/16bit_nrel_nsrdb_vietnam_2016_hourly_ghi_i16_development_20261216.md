# NREL NSRDB Vietnam 2016 hourly GHI int16 development

## Outcome

Accepted `nrel_nsrdb_vietnam_2016_hourly_ghi_i16`, the first 16-bit surface solar-irradiance family. It is also the first family drawn from the NREL NSRDB archive itself.

Each sample is one NSRDB grid site's complete 2016 hourly global horizontal irradiance (GHI) series, `ghi[:, gid]`. These are integer W/m² values from the NSRDB physical solar model (PSM, a satellite retrieval), in native int16 storage.

The family is distinct from nearby local families:
- `open_meteo_hourly_shortwave_radiation`: the same physical quantity, but 32-bit reanalysis data for 5 locations.
- `nasa_power_daily_solar_flux`: 64-bit daily values.
- `oedi_inspire_agrivoltaic_ground_irradiance_f64`: SAM-simulated under-array irradiance at 64 bits, a different product.

Novelty is labelled `new_content_same_modality`, not `new_quantity`.

## Source and rights

- Source: `https://nrel-pds-nsrdb.s3.amazonaws.com/vietnam/vietnam_2016.h5`, the only object under `vietnam/`.
- Pinning:
  - 6,428,546,554 B, ETag `"77daa6ece26a5cfa7160c259ba130014-767"`, last modified 2020-07-24.
  - Checked by a HEAD request, plus `If-Match` on every range request.
- Access: public, anonymous and not requester-pays. The object is read by HTTP Range only and never fetched whole.
- License: CC BY 3.0 US. The AWS Open Data Registry entry `datasets/nrel-pds-nsrdb.yaml` states "License: Creative Commons Attribution 3.0 United States License" for the whole bucket `arn:aws:s3:::nrel-pds-nsrdb/`.
- Attribution: NREL / NSRDB; Sengupta et al. (2018), RSER 89:51-60.

## Shape and conversion

**File layout.** The file is HDF5 with a v0 superblock.

- `/ghi`:
  - int16 LE, shape `[8784, 75361]` (hour x site).
  - Chunks `[1344, 744]` with no filters (1,999,872 B each).
  - Version-1 chunk B-tree rooted at 3,572,655,762, with 714 leaves.
  - `scale_factor = 1`, `unit = W/m2`.
- `/coordinates` (float32 lat/lon) and `/time_index` (2016-01-01 00:00 to 2016-12-31 23:00 UTC) are read contiguously.

**Selection** (fixed, deterministic):
- Site-chunk columns `c = 1 + 3i`, `i = 0..33`. The partial 102nd column is never used.
- In-chunk offsets `3, 9, ..., 741`, so `gid = 744c + 3 + 6k` (4,216 gids, 747..75141).
- The result is a lattice of about 0.3° over 7–24°N, 100–111°E, land and sea.
- All 7 time chunks are used. The last one is truncated to 720 rows, and its rows 720–1343 are verified as zero fill.

**Conversion.** Chunk addresses come only from the B-tree leaves; the resolved chunk list is pinned by sha256 `e77c8122…c232`. The stored int16 values are copied unchanged, one column per site, and written as `gid_<gid>.bin`.

**What is emitted.** Only GHI. DNI, DHI, temperature and wind are excluded. Latitude and longitude appear only in index rows.

**Missing-value policy.** There is no fill attribute. Zeros are physical night values and are kept. A site with any value outside 0–1500, or a constant series, is excluded. verify.sh applies this rule in both directions.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 4,216 (0 excluded) |
| Values per sample | 8,784 (17,568 B) |
| Primary values | 37,033,344 |
| Primary bytes | 74,066,688 |
| Value range | 0–1094 W/m², 1,090 distinct values, no negatives |
| Zero fraction | 0.5106 overall; 0.5007–0.5241 per site |
| Per-site maximum | 994–1094 |
| Download | 477,917,292 B in 256 range files (238 chunks plus metadata, coordinates and time_index) |
| Aggregate sample SHA-256 (index order) | `ba2b3d0f4308ee37432de01345561c4c3d0a2dfd46b805c64e1a8e8c39bf1715` |
| Strict v2 | STRONG; nearest `tr_ood:fsa_softflex2048_pressure_frames_u16` (fdist 0.4934, d_bf 0.021, c_top3 0.081); best_bf 3.19 (`zl.sparse_num`); gap -0.94% |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `bash verify.sh` myself. It passed in 6.7 s: an independent B-tree walk, struct re-extraction of every value, an index and policy check, midnight (17 UTC) zeros on every day, unique hashes, and manifest totals.
- **Local-only build:** `build.sh` reads only the local range cache. No credentials or authorization headers appear anywhere in the recipe.
- **Bytes, physical plausibility:** I decoded 7 spread samples with `struct`.
  - Diurnal means peak at 05 UTC (local noon) and are nonzero at 23 UTC at lon 111.
  - North (lat ~21) has a January daily max of about 400 W/m² against about 870 in June, while the south (lat 7) is flat. The sun geometry and northern winter overcast are consistent.
  - Values are cloud-modulated day arcs separated by exact-zero nights.
- **Bytes, near-duplicates:** none among the 4,182 neighbour pairs 0.3° apart. Daytime MAD is min 47.7, median 69.3, max 251.6 W/m², and the daytime exact-match fraction is at most 0.115.
- **Live cross-check:** a 1,488-byte S3 range read of chunk (2688, 72168), row 600, was byte-identical to the cache, and the sample value matched.
- **Rights:** I fetched the registry YAML myself and confirmed the bucket-wide CC BY 3.0 US line.
- **Novelty:**
  - `novelty.py --url`: the only match is this recipe.
  - Breadth keys: 0 same-type, 0 same-instrument and 0 same-archive entries.
  - No surface-irradiance family exists at 16 bits, locally or downstream.
  - Hourly shortwave already exists at 32-bit (Open-Meteo), so the label is `new_content_same_modality`.
- **Strict v2:** the redundant-series, sibling-clone, fill and interleave lists are all empty.
- **Volume:** the extraction ratio is about 15%, from thinning to every 6th site inside fetched chunks. It is tolerable given 74 MB of kept signal and the documented decorrelation rationale.
