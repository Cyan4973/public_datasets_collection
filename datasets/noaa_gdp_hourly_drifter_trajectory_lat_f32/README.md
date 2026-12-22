# noaa_gdp_hourly_drifter_trajectory_lat_f32

Hourly **latitude** and **longitude** of GPS-tracked NOAA Global Drifter Program (GDP)
surface drifters. The source is the GDP hourly dataset v2.01.1 (Elipot et al.; NCEI 0248584,
doi:10.25921/x46c-3620), read from the NOAA Open Data Dissemination bucket on AWS
(`s3://noaa-oar-hourly-gdp-pds/latest/gdp-v2.01.1.zarr`, public anonymous HTTPS).
Each sample is one complete drifter trajectory, and lat and lon are two separate
homogeneous float32 series.

The values are the GDP DAC's **quality-controlled, interpolated hourly position estimates**
(Elipot et al. 2016 method). They are not raw GPS fixes.

## Scope and selection

The zarr store is a contiguous ragged array: 19,396 trajectories and 197,214,787 hourly
observations, delimited by `rowsize`. A trajectory is kept when:

| criterion | source | excluded |
|---|---|---|
| `location_type == 1` (GPS; the array's `comments` attribute reads `"0 (Argos), 1 (GPS)"`) | `location_type/0` | 12,408 Argos |
| `rowsize >= 1000` hourly points | `rowsize/0` | 770 short GPS |
| `end_date` finite and `< 2020-01-01T00:00:00Z` | `end_date/0` | 706 NaN + 2,920 ending 2020+ |

That selects **2,592 trajectories**. The build dropped one of them (see below), so the
realized output is **2,591 trajectories** with 21,499,342 values per series (median 5,712
points, range 1,005-46,895): 85,997,368 bytes per series, 171,994,736 bytes in total.

### Why the 2020 cut (precision regime)

`lat`/`lon` are declared `<f8`. In the author-phase probe (2026-12-22, lat chunks 300, 350,
380, 400, 420, 450, 480, 500 and 511), every GPS drifter was **either fully float32-exact or
fully float64**, and the split follows the trajectory's last good date:

- 71/71 sampled GPS drifters ending ≤ 2019-12-19 are float32-exact (low 29 mantissa bits zero);
- 94/94 sampled GPS drifters ending ≥ 2020-01-06 carry full float64 positions. This includes
  drifter 300234060753420 (index 11775), which ends 2020-02-27; an earlier probe had flagged it
  as an anomaly.

The full build shows the end-date cut is a close proxy for the precision regime, but not an
exact one:

- one pre-2020 drifter, 300234064824080 (index 15058, ends 2019-11-03, 14,028 points), carries
  full float64 positions (14,028/14,028 lat and 14,000/14,028 lon values not float32-exact). The
  per-value check drops it.
- of the 1,248 2020+ GPS drifters lying fully inside the pinned chunks, 4 are float32-exact.
  They stay excluded, because the selection is fixed from metadata and is never chosen by
  looking at the values.

So the kept set is the float32 regime of this product, and narrowing it is lossless.

The selection is metadata-only, so the download fetches just the chunks it needs. Exactness
is still asserted for **every value**: a drifter with any NaN, inf or non-float32-exact
value in lat or lon is dropped from both series and counted in
`filtered/<id>/build_stats.json`. Realized: 1 drop (`lat:not_float32_exact`, the drifter
above), 0 NaN drops. No NaN is ever written.

### Time gaps

Inside a trajectory the step is 1 h. The hourly product leaves gaps where the raw fixes are
too sparse. In the probe of chunk 380, about 0.05% of steps were not 1 h. A few trajectory
records also span multi-year transmission gaps. In the built output, 239 of the 2,591
drifters have at least one hourly |Δlat| > 1° (144 of them exactly one such step). The
median per-drifter maximum is 0.051°, the largest is 44.4°. The four largest jumps
(indices 9400, 9615, 13484, 9993) were checked against the source `time` array (probe
2026-12-22): they sit on time gaps of 24,836 h, 18,834 h, 17,653 h and 12,574 h. These are
gaps inside a single published record, not decode errors, and they are kept as published.

## Pipeline

- `discover.sh` / `scripts/discover.py` are maintainer tools. They re-list the bucket, apply
  the selection, and write `resources.tsv`: 471 objects (metadata, 4 trajectory arrays,
  233 lat + 233 lon chunks with indices 134..458), each with size and MD5. The MD5 is the S3
  single-part ETag; no object has a `-N` multipart suffix.
- `download.sh` fetches exactly those objects (682,067,924 bytes) with resumable curl
  (`-C -`, `--speed-limit/--speed-time`, no `--max-time`) and checks each one's size and MD5.
  It then runs `scripts/validate_download.py`, which:
  - checks the `.zarray` contracts and the attributes the selection depends on;
  - re-derives the chunk set from the metadata and requires it to equal the pinned set;
  - decodes every chunk and range-checks the values.
- `build.sh` runs the decoder self-test, the validation and `scripts/build.py`. The build:
  - decodes the chunks;
  - slices each trajectory by cumulative `rowsize` across chunk boundaries (never truncated);
  - narrows `<f8` to `<f4` exactly and writes `samples/<id>/{lat,lon}/gdp_<traj_index>_<drifter_id>.bin`;
  - writes `index/<id>/samples.jsonl`, with min/max computed from the stored float32 values.
- `verify.sh` runs the self-test and `scripts/verify.py`, which:
  - re-implements the selection, re-decodes every trajectory and requires byte-exact equality
    with the sample files;
  - checks the index fields, stored-dtype min/max, ranges (lat ±90, lon ±180), NaN-free,
    ≥ 100 distinct values, the fill-like-run check, duplicates and lat/lon pairing;
  - checks the floors, the 1 GB cap and the manifest counts.

## Decoder

`scripts/gdp_zarr.py` is pure stdlib. Its LZ4 block decoder, byte unshuffle and c-blosc v1
block parsing are copied verbatim from the accepted
`datasets/hf_grandtour_anymal_anydrive_joint_position_f32/scripts/gt_zarr.py`. It adds a
whole-chunk decoder that requires the blocks to tile the frame exactly.

`scripts/selftest_decoder.py` encodes synthetic frames and covers split streams, non-split
blocks, stored streams, memcpy frames, a leftover block, out-of-order blocks, typesize 1/4/8,
and malformed-frame rejection. It also checks the header of two real chunks: nbytes 3,081,488,
blocksize 1,048,576, 3 blocks of which 2 split. Real data checks: decoded latitudes form
smooth tracks (median per-drifter max hourly |Δlat| 0.047°), and the larger steps line up
with time gaps in `time`.

## Breadth (Strict v2)

`zlsim.py gate` on the full built output (2,591 drifters per series) returned **OK**:

| series | nearest family | fdist | d_bf | c_top3 | best_bf | gap_pct |
|---|---|---|---|---|---|---|
| lat | `nasa_pds_lola_rdr_spot_radius_range_i32` | 0.200 | 0.172 | 0.172 | 2.62 | -6.1 |
| lon | `physionet_cogwear_galaxy_watch4_ppg_green_raw_u32` | 0.325 | 0.185 | 0.216 | 3.00 | -3.5 |

No clone, redundant series, sibling clone, fill warning or interleave warning was reported.
No opensky, AIS, DFL or other trajectory family appears among the 10 nearest neighbours of
either series. The author-phase probe on 71 drifters gave the same nearest families.

## License

US Government work published as NOAA open data. The AWS Open Data registry says:
"NOAA data disseminated through NODD are open to the public and can be used as desired",
with attribution requested and no implied endorsement. The zarr global attribute reads
`license: freely available`. The NCEI ISO record for accession 0248584 says
`accessLevel: public` and lists only citation and liability constraints. Cite
doi:10.25921/x46c-3620.
