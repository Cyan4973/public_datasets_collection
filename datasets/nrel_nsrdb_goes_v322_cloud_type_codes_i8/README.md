# NREL NSRDB GOES v3.2.2, 2010: half-hourly satellite cloud-type codes (native int8)

This recipe collects the satellite cloud-type classification that drives the
NREL National Solar Radiation Database (NSRDB) physical solar model. The
source is the GOES aggregated v3.2.2 product for 2010. Each sample is one NSRDB
grid site's complete 2010 series: 17,520 half-hourly codes, stored natively as
signed int8.

Code table (from the dataset's `psm_units` / `units` attribute): -15 N/A,
0 clear, 1 probably clear, 2 fog, 3 water, 4 super-cooled water, 5 mixed,
6 opaque ice, 7 cirrus, 8 overlapping, 9 overshooting, 10 unknown, 11 dust,
12 smoke. `data_source` = `UW-GOES` (the University of Wisconsin PATMOS-x /
CLAVR-x cloud-type algorithm on GOES-East/West imagery).

## Source and license

- The object is `https://nrel-pds-nsrdb.s3.amazonaws.com/GOES/aggregated/v3.2.2/nsrdb_2010.h5`:
  1,599,024,650,686 B, last modified 2025-04-12, ETag
  `"2cd10cd923a20d7435752093a215a1e4-5957"`. Access is public, anonymous and
  not requester-pays, and Range requests are supported. The same prefix holds
  one such file per year from 1998 on. Only 2010 is used.
- The license is CC BY 3.0 US. The AWS Open Data Registry entry
  `datasets/nrel-pds-nsrdb.yaml` says
  "License: Creative Commons Attribution 3.0 United States License". This is
  the same statement the accepted `nrel_nsrdb_vietnam_2016_hourly_ghi_i16`
  relies on. Attribute NREL / NSRDB and cite Sengupta et al. (2018),
  RSER 89:51-60.

## File layout (probed by range, 2026-12-16)

The file is HDF5 with a v0 superblock, 8-byte offsets, v1 object headers and
a symbol-table root group with 28 members (`cloud_type`, `cloud_fill_flag`,
`fill_flag`, `ghi`, `meta`, `time_index`, and others).

- `/cloud_type` has shape `[17520, 2018267]` (time x site) and type int8
  signed. It uses chunked layout v3 with chunk `[2000, 1000]` (element size
  1), no filter pipeline (so each chunk is exactly 2,000,000 B), and a
  version-1 chunk B-tree rooted at 1,562,681,797,870. The tree has three
  levels and 18,171 leaves (9 time x 2019 site chunks). Its nodes are
  scattered between the data chunks near the end of the file.
  - Attributes: `scale_factor = psm_scale_factor = 1.0`,
    `physical_min = -15`, `physical_max = 12`, `data_source = "UW-GOES"`, and
    `units` / `psm_units` hold the code table above.
  - The last time chunk (origin 16000) is stored full size. Its rows
    1520..1999 are zero fill beyond the extent and are never emitted.
- `/meta` is a contiguous compound table of 2,018,267 rows of 130 B at offset
  444,144. Members: latitude f32, longitude f32, elevation i16, timezone i16,
  country S36, state S31, county S51.
  - Gids are ordered by longitude, west to east (-180 to -22.5). Within one
    0.04-degree longitude strip, latitude descends.
  - A 1000-gid site chunk usually covers two longitude strips over tens of
    degrees of latitude. In sparse island or coastal areas it covers more.
- `/time_index` holds 17,520 fixed 25-byte strings, from
  `2010-01-01 00:00:00+00:00` to `2010-12-31 23:30:00+00:00` every 30 minutes
  (UTC).

## Selection (fixed)

- **Site-chunk columns:** `c = 40 + 80i` for `i = 0..24`, i.e. 25 of the
  2018 full 1000-site columns (gids 40,000..1,960,999), about 6 degrees of
  longitude apart from 152 W to 42 W. The partial 2019th column is never used.
- **Sites within a column:** in-chunk offsets `3, 9, ..., 999` (stride 6,
  167 sites), so `gid = 1000c + 3 + 6k`. Within a longitude strip that is
  0.24 degrees of latitude apart.
  - In probed columns, adjacent gids agree on 81-88 % of half-hours.
  - Sites 6 gids apart agree on 61-66 %, so stride 6 avoids near-duplicate
    neighbours.
- **Time chunks:** all 9 are used (the last one truncated to 1520 rows).
- **Variable:** `cloud_type` only. The sibling int8/uint8 variables
  `cloud_fill_flag`, `fill_flag`, `surface_albedo`, `alpha`, `ssa` and
  `asymmetry` are deliberately not added.

The candidate sites span about 21 S to 60 N. Countries in a probe of the full
selection: United States 1160, Canada 955, Brazil 795, no country (ocean or
island cells) 362, Mexico 223, Peru 174, others.

Realized scope (build of 2026-12-16): 4,130 kept samples of the 4,175
candidates (45 excluded: 3 exact and 42 near duplicates, none for N/A or
constancy) × 17,520 int8 values = 72,357,600 B. The kept sites span 20.99 S to
59.97 N and 151.78 W to 42.06 W. By country: United States 1150, Canada 929,
Brazil 795, no country 355, Mexico 222, Peru 174, Colombia 117, Venezuela 115,
others. The download was 476,579,563 B: 225 chunks of 2,000,000 B, about
21 MB of B-tree and header blocks, 3.25 MB of `/meta` rows and 0.44 MB of
`/time_index`.

## Missing values, duplicates and caveats

- `-15` (N/A) is kept natively (byte `0xF1`). It does not occur in any of
  the 225 selected chunks (449.6 M used values), so every per-site N/A
  fraction is 0 and the > 0.80 N/A rule excluded nothing. Codes 5 (mixed),
  11 (dust) and 12 (smoke) are in the table but are absent as well. The kept
  output uses codes 0-4 and 6-10: 0 clear 33.3 %, 7 cirrus 19.1 %, 4
  super-cooled water 14.5 %, 3 water 9.7 %, 1 probably clear 8.4 %, 8
  overlapping 7.2 %, 6 opaque ice 6.0 %, 2 fog 1.6 %, 9 overshooting 0.18 %,
  10 unknown 0.05 %. The per-site mode share has a median of 0.35 and a
  maximum of 0.82; 2 of the 4,130 sites are at or above 0.80 (no site was
  dropped for this; it is reported, not filtered).
- Site policy, applied in gid order:
  1. Exclude a site with N/A fraction > 0.80.
  2. Exclude a constant site.
  3. Exclude a site that is byte-identical to an earlier kept site.
  4. Exclude a site that equals an earlier kept site of the same column at
     ≥ 95 % of the 17,520 steps.

  Rules 3-4 address a real effect at high latitude near the GOES disk edge
  (Alaska, northern Canada), where one coarse satellite pixel is replicated
  into several neighbouring 4-km cells. In the full build, 3 exact and
  42 near duplicates (agreement 0.955-0.994) were excluded. Forty-one of
  them are in columns 40, 120, 200 and 280 north of 49 N. Three are elsewhere
  (27.8 N and 28.0 N in Baja California, 40.6 N in Indiana, 21.0 S in Chile).
  There, a cell in a column's second longitude strip copies its neighbour in
  the first strip. Exclusions and reasons go to `filtered/<id>/build_stats.json` and
  `sites.tsv`, and `verify.sh` re-applies the policy both ways. The highest
  remaining same-column agreement is below 95 %.
- `cloud_type` may contain values that NSRDB gap-filled or imputed. The
  sibling `cloud_fill_flag` marks them. That flag is not emitted, and filled
  values are kept as distributed.
- The data are categorical codes, not magnitudes. The producer's ordering
  runs roughly from clear through liquid to ice and multilayer cloud. The
  precedents are accepted categorical families (`dwd_cdc_hourly_present_weather_ww_code_u8`,
  `noaa_mrms_conus_precipflag_codes_u8`, `cloudnet_juelich_target_classification_u8`).

## Pipeline

- **`download.sh`**
  1. Runs `scripts/selftest.py` on synthetic HDF5 files with the same
     structure as the real file: a two-level chunk B-tree whose leaves and
     chunks are allocated out of raster order with gaps, a partial last time
     chunk, a compound `/meta`, float64 and fixed-string attributes, and a
     decoy `cloud_fill_flag` dataset. It checks chunk placement, `/meta`
     decoding, extraction and the site policy against the ground truth. It
     also checks that `scale_factor != 1`, a wrong `data_source`, wrong dims,
     an out-of-table code (13), a nonzero fill tail and truncated ranges are
     all rejected.
  2. Checks size and ETag with a HEAD request.
  3. Iterates `scripts/nsrdb_ct.py need`, which names the missing ranges.
     These are 64 KiB-aligned metadata blocks first, then the exact
     `time_index`, `/meta` and chunk ranges. curl fetches them in parallel,
     each with retries, stall-based speed limits (`--speed-limit 1024
     --speed-time 120`) and `If-Match: <ETag>`. `commit` keeps only files of
     exact length.
  4. Finishes by validating the header, the B-tree leaf count, the time span
     and the pinned sha256 of the resolved chunk list
     (`e04a8f80d9fbfaa0822fe3c4d3ec6f8c2f184edc1653689df758032b31f88d6a`).
     It also checks that every used byte of every chunk is a valid code and
     that the fill tail is zero.
- **`build.sh`** works from local files only. It re-resolves the plan from
  the cache, gathers each selected site's 17,520 codes, applies the site
  policy, and writes `samples/<id>/cloud_type_i8/gid_<gid>.bin` plus
  `index/<id>/samples.jsonl`. Index rows carry gid, latitude, longitude,
  elevation, country, min, max, distinct codes, N/A fraction and mode
  fraction as auxiliary metadata.
- **`verify.sh`**
  - Re-walks the whole chunk B-tree (18,171 leaves) with an independent
    walker that starts at the pinned root.
  - Re-decodes every selected chunk with `struct` as int8 and checks the code
    table and the fill tail.
  - Re-gathers each site and compares its bytes to the samples.
  - Re-applies the site policy both ways, and checks the index fields,
    coordinates and domain, and the manifest totals.

## Novelty

- There is no satellite cloud-type time series in the corpus. The nearest
  categorical 8-bit families are different products:
  - Cloudnet target classification is a ground radar/lidar time-height grid.
  - The FMI radar hydrometeor class is a PPI raster.
  - MRMS precipitation flags are a CONUS raster per time step.
  - DWD present-weather ww codes are synoptic observer codes.
- The same bucket supplies the accepted 16-bit GHI recipe (a different file,
  quantity and width).
- An early Strict v2 run on 501 probe series (3 columns, stride 6) gave
  verdict OK. The nearest family was
  `opendata_bcn_bicing_station_bikes_available_u8` (fdist 0.24, d_bf 0.30).
  There were no clones and no fill warning (mode share 0.59), and the
  production gap was -4.2 %.
