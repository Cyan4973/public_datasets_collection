# NREL WIND Toolkit Vietnam 2016 hourly 100 m wind speed uint16 development

## Outcome

Accepted `nrel_wtk_vietnam_2016_hourly_windspeed_100m_u16`, the first family from the NREL WIND Toolkit archive (`nrel-pds-wtk`).

Each sample is one WIND Toolkit 2-km grid site's complete 2016 hourly series of wind speed at 100 m above ground, `windspeed_100m[:, gid]`. These are WRF mesoscale-model values in native uint16 storage, in units of 0.01 m/s.

The family is distinct from nearby local families:
- `noaa_isd_lite` (`isd_wspd`): observed 10 m station wind, int16, 0.1 m/s, with sentinel codes.
- ERA5 u/v pressure-level wind: f32.
- `open_meteo_hourly_wind`: f32.
- `nasa_power_daily_wind`: daily, f64.
- `gwa_v4_country_wind_speed_100m_f32`: a climatological mean raster.

Hourly wind speed already exists at 16 bits, so novelty is labelled `new_content_same_modality` (new archive), as for the sister `nrel_nsrdb_vietnam_2016_hourly_ghi_i16`.

The first build took 8 contiguous 744-site columns, whose adjacent 2-km sites correlated at r = 0.982. The judge's repair cycle 1 replaced it with a sparse lattice at the same output size.

## Source and rights

- **Source:** `https://nrel-pds-wtk.s3.amazonaws.com/vietnam/wtk_vietnam_2016.h5`.
- **Pinning:**
  - 664,086,414,728 B, ETag `"2478e337871215af2e7ad57fc433144a-9896"`, last modified 2020-11-13.
  - Pinned by HEAD and by `If-Match` on every range request.
- **Access:** public, anonymous and not requester-pays. The object is read by closed HTTP ranges only and never fetched whole.
- **License:** CC BY 3.0 US. The AWS Open Data Registry entry `datasets/nrel-pds-wtk.yaml` states "License: Creative Commons Attribution 3.0 United States License" for `arn:aws:s3:::nrel-pds-wtk/` and lists `arn:aws:s3:::nrel-pds-wtk/vietnam/` explicitly.
- **Attribution:** NREL / WIND Toolkit; Draxl et al. (2015), Applied Energy 151:355-366.

## Shape and conversion

**File layout.** HDF5 with a v0 superblock.
- `/windspeed_100m`:
  - uint16 LE, shape `[8784, 1037610]` (hour x site).
  - Chunks `[1344, 744]` with no filters (1,999,872 B each).
  - Version-1 chunk B-tree rooted at 488,323,515,520, with 3 levels.
  - `scale_factor = 100`, `fill_value = 65535`, `units = m s-1`.
- `/coordinates` is chunked float32 `[249996, 2]` with a 5-leaf B-tree rooted at 83,237,400.
- `/time_index` is contiguous at 6,144 and covers 2016-01-01 00:00 to 2016-12-31 23:00 UTC.

**Selection** (fixed, by delivered order only):
- Site-chunk columns `c_i = floor((2i+1)*1394/64)`, `i = 0..31` (21…1372). The partial 1395th column is never used.
- In-chunk offsets `s = 2 + 4j`, `j = 0..185`, so `gid = 744c + s`.
- That gives 32 meridian runs 0.53–0.55° of longitude apart, with sites 7.4–8.1 km apart along each run. The runs cover land (Myanmar, Thailand, Laos, Cambodia, Vietnam, southern China) and sea.

**Fetch and conversion.**
- The pruned B-tree walk visits 175 nodes and resolves 224 chunks. The chunk list is pinned by sha256 `3c653ce0…2cbf2d`.
- Each column's 7 chunks are read as C-order `[1344, 744]` arrays. The last chunk is cropped to 720 rows, and its rows 720–1343 are verified zero.
- Stored values are copied unchanged, with no scaling, one column per site, written as `gid_<gid:07d>.bin`.

**What is emitted.** Only `windspeed_100m`. Other heights, direction, temperature, pressure and the 2017/2018 files are excluded. Coordinates appear only in index rows and `sites.tsv`.

**Missing-value policy.** A site with any 65535 or a constant series is excluded. None were excluded. Zeros are kept as real calm hours.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 5,952 (0 excluded) |
| Values per sample | 8,784 (17,568 B) |
| Primary values | 52,282,368 |
| Primary bytes | 104,564,736 |
| Value range | 0–4375 (0–43.75 m/s), 3,674 distinct; mean 5.83 m/s; p1/p50/p99 = 0.40/5.24/16.64 m/s |
| Zeros / fill | 68 zeros (1.3e-6); no 65535 |
| Per-site | distinct 562–2266 (median 1376); max 10.26–43.75 m/s; mean 2.1–9.5 m/s; mode fraction ≤ 0.010 |
| Download | about 450 MB by range (224 chunks = 447,971,328 B plus about 2.2 MB of metadata) |
| Aggregate sample SHA-256 (index order) | `e57d88e1199539f9389cee647a963be7a2710560c44c6b7eceb079561e4dae19` |
| Strict v2 | OK; nearest `local:epa_radnet_fixed_gamma_window_cpm_u16` (fdist 0.1592, d_bf 0.126, c_top3 0.126); best_bf 1.734 (`zl.delta_int`); gap +0.14% |

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `bash verify.sh` myself, and it passed in 12 s. It does an independent pruned B-tree walk from the pinned root, re-extracts every value with struct, re-applies the policy both ways, checks plausibility (max ≤ 10000), the distinct and mode floors, coordinates, sha256 uniqueness and the manifest totals.
- **Local-only build:** `build.sh` reads only the local range cache, and there is no network code in the build or verify path. No credentials or auth headers appear in any script.
- **Bytes, chunk stitching:** across 744 sites, the mean |Δ| at the 6 chunk seams sits at the 13th–68th percentile of all hours, so seams look like ordinary hours.
- **Bytes, physical plausibility:**
  - There is a diurnal cycle (5.49 m/s at 02 UTC up to 6.19 m/s at 11–12 UTC).
  - The largest jumps cluster over consecutive hours on 2016-04-17, a weather event.
  - The maximum of 43.75 m/s is consistent with a South China Sea typhoon at 100 m.
- **Live cross-check:** a 1,488-B `If-Match` S3 range read of chunk (2688, 372000), row 600, was byte-identical to the cache. All 186/186 samples of that column matched it at hour 3288.
- **Near-duplicates:**
  - Stride-4 neighbours along a run have raw r p50 0.96, but hourly increments correlate at r p50 0.54 (0.888 at 2 km before the repair).
  - The equal-value fraction is at most 1.5%, and the median |a−b| is 0.41 m/s.
  - Next-column pairs have r 0.33.
  - There are no exact duplicates.
- **Rights:** I fetched the registry YAML myself and confirmed the bucket-wide CC BY 3.0 US line and the explicit `vietnam/` resource.
- **Novelty:**
  - `novelty.py --url` and `--terms` match only this candidate. I ran novelty.py through a wrapper in /tmp because it crashes on another recipe's malformed bracketed URL, a tool bug to fix separately.
  - The breadth keys give 0/0/0 entries.
  - Hourly 16-bit wind speed already exists (`isd_wspd`, observed), so the label is `new_content_same_modality`.
- **Caveat:** the range cache still holds 56 unused chunks from the first build. They are harmless, and a fresh `download.sh` fetches only the 224 pinned chunks.
