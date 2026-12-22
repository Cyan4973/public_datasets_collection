# NOAA GDP hourly drifter trajectory float32 development

## Outcome

Accepted `noaa_gdp_hourly_drifter_trajectory_lat_f32` from the NOAA Global Drifter Program hourly dataset v2.01.1 (Elipot et al.; NCEI accession 0248584; doi:10.25921/x46c-3620). It is read from the NOAA Open Data Dissemination bucket on AWS.

This is the retry asked for by the rejected `noaa_gdp_hourly_drifter_trajectory_latlon_f64` (2026-11-30). That attempt failed on width honesty: the `<f8` lat/lon positions are float32 values stored widened. This recipe restores them losslessly to native float32, checking the round-trip on every value.

- **What it adds:** Lagrangian ocean-surface drifter trajectories, a new source within the existing `trajectory_positions` measurement type.
- **Existing 32-bit neighbours:** AIS, OpenSky and DFL tracking.
- **Downstream:** no drifter material at any width.

The dataset id says `lat`, but the recipe carries two primary series, `lat` and `lon`. The manifest name and README state this. It is a naming wart only, not a scope problem.

## Source and rights

- **Source:** `s3://noaa-oar-hourly-gdp-pds/latest/gdp-v2.01.1.zarr` (zarr v2, consolidated metadata, `date_created` 2024-07-30, history "version 2.01.1"). It is read over public anonymous HTTPS.
- **Pinned objects:** 471, each by size and single-part S3 MD5 ETag:
  - `.zmetadata`;
  - `rowsize/0`, `location_type/0`, `id/0` and `end_date/0`;
  - 233 lat and 233 lon chunks (indices 134..458).
- **Download size:** 682,067,924 bytes.
- **Licence:** the AWS Open Data registry entry for this bucket reads: "NOAA data disseminated through NODD are open to the public and can be used as desired". Attribution is requested, and endorsement must not be stated or implied.
  - The zarr global attribute reads `license: freely available`.
  - The NCEI ISO record for 0248584 has `accessLevel: public`, with only citation and liability constraints.
- **Safety:** these are ocean instrument positions, with no personal data and no credentials.

## Shape and conversion

Each natural record is one drifter trajectory: one row of the contiguous ragged array, delimited by cumulative `rowsize`, sliced across chunk boundaries and never truncated.

**Selection (metadata only):**
- `location_type == 1`: GPS, according to the array's `comments` attribute "0 (Argos), 1 (GPS)". This excludes 12,408 Argos drifters.
- `rowsize >= 1000`: excludes 770 short GPS drifters.
- `end_date` finite and before 2020-01-01: excludes 706 drifters with NaN end dates and 2,920 ending 2020 or later.
- 2,592 trajectories are selected.

**Why the 2020 cut:** trajectories ending 2020 or later carry full float64 positions.
- The build confirms the split is a close proxy but not an exact one. One pre-2020 drifter (index 15058, id 300234064824080) has full float64 positions; the per-value exactness check drops it and counts it.
- 4 of the 1,248 fully pinned 2020+ GPS drifters happen to be float32-exact. They stay excluded, so the selection never depends on looking at values.

**Decode:**
- Pure-stdlib c-blosc v1 + LZ4 + byte unshuffle (core copied verbatim from the accepted `gt_zarr.py`), then `struct.unpack('<385186d')`.
- Each value is narrowed to `<f4` only if `struct.pack('<f')` round-trips exactly.
- No NaN is written. Index min/max are computed from the stored float32 values.

**Source structure kept as published:**
- The values are the DAC's QC'd, interpolated hourly estimates, not raw GPS fixes.
- Rare time gaps sit inside a trajectory: 406 hourly |Δlat| steps exceed 1° (1.9e-5 of all steps), in 239 drifters.

## Accepted output

| series | samples | values | bytes | min / median / max values per sample |
|---|---|---|---|---|
| lat | 2,591 | 21,499,342 | 85,997,368 | 1,005 / 5,712 / 46,895 |
| lon | 2,591 | 21,499,342 | 85,997,368 | 1,005 / 5,712 / 46,895 |
| **total** | **5,182** | **42,998,684** | **171,994,736** | |

**Strict v2: OK**

| series | nearest family | fdist | d_bf | c_top3 | best_bf | production gap |
|---|---|---|---|---|---|---|
| lat | `nasa_pds_lola_rdr_spot_radius_range_i32` | 0.200 | 0.172 | 0.172 | 2.62 | −6.1% |
| lon | `physionet_cogwear_galaxy_watch4_ppg_green_raw_u32` | 0.325 | 0.185 | 0.216 | 3.00 | −3.5% |

No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **gate:** `python3 tools/autocollect/gate.py staging/noaa_gdp_hourly_drifter_trajectory_lat_f32` passes with no warnings.
- **verify.sh:** I ran it myself and it passed (about 25 s):
  - decoder self-test, including the headers of two real chunks;
  - the selection rebuilt independently (selected 2592, written 2591, dropped 1);
  - every trajectory re-decoded with byte-exact equality to the sample files;
  - index and manifest counts.
- **build.sh:** runs only local scripts (no network).
- **Decoder independence:** for lat/300, lon/450 and lat/134, I wrapped each Blosc1 LZ4 stream in a legacy LZ4 frame, decoded it with `/usr/bin/lz4`, and applied my own byte unshuffle. The output is identical to `gdp_zarr.decode_chunk` on all three chunks.
- **Bytes**, checked with stdlib `struct` on 10 samples in detail and all 2,591 in a full pass:
  - **Ranges:** lat stays within ±90 and lon within ±180. Tracks are smooth, with a median hourly step of 0.003–0.01°, which matches surface-current drift.
  - **Lattice:** every sampled lat and lon value in every drifter equals `float32(round(x, 5))`. That is one homogeneous 1e-5° lattice.
  - **Width:** the mantissa is fully used (median trailing zero bits 0–1), so the width is honest.
  - **Linear interpolation:** median share 0.9%, maximum 30%.
  - **Duplicates:** no 32-value windows are shared across drifters (84,976 checked).
- **Time gaps:** I fetched `time/238` (37 KB, ETag `d0e35b1d8dc36ac22c973ab54814f6fa`) and decoded it with the recipe decoder. Drifter 9400 is strictly hourly except for one 328 h gap and a 24,836 h gap at exactly sample index 13,381 (2014-01-17 to 2016-11-17), where its 44.4° jump sits. The large jumps are published source gaps, not decode errors.
- **Rights:** I opened the AWS registry YAML (the NODD licence names this bucket's ARN) and the NCEI ISO XML (`accessLevel: public`), and read the zarr `.zattrs` (`license: freely available`). No credentials appear in any script.
- **Novelty:** `novelty.py` crashes on another recipe's malformed URL ("Invalid IPv6 URL"). This is a tool bug. I ran it through a scratch wrapper in /tmp that catches the parse error, without modifying the repo.
  - The GDP bucket URL matches only this staging recipe.
  - Registry and ledger term matches show only the rejected 64-bit attempt.
  - There are no downstream drifter families.
  - The 32-bit `trajectory_positions` neighbours (AIS, OpenSky, DFL) share neither the instrument line nor the archive.
- **Volume:** the recipe takes the whole float32-regime GPS population (no subsampling). 172 MB of output from 682 MB of compressed float64 chunks is acceptable for this much kept signal.
