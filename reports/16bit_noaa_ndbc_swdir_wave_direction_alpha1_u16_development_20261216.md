# NOAA NDBC swdir per-band mean wave direction (alpha1) uint16 development

## Outcome

Accepted `noaa_ndbc_swdir_wave_direction_alpha1_u16` from the NOAA National Data Buoy Center historical spectral wave archive (`swdir` product, calendar year 2022).

This family is distinct from the accepted `noaa_ndbc_wave_spectral_density_f64` recipe. That recipe uses the `swden` files: non-directional spectral energy density in m²/Hz, float64. This recipe uses the `swdir` files: alpha1, the mean direction from which wave energy arrives in each frequency band. alpha1 is published as integer degrees true, a circular quantity. It is also distinct from `noaa_ndbc_stdmet_historical` (bulk meteorology, one MWD per hour) and from downstream `ndbc_wdir` (wind direction, 64-bit). No local, staging or downstream recipe uses the swdir files.

## Source and rights

- Source: https://www.ndbc.noaa.gov/data/historical/swdir/ (`<station>d2022.txt.gz`). The format is described at https://www.ndbc.noaa.gov/faq/measdes.shtml.
- Files: all 102 `d2022` station files in the listing (server last-modified 2023-02-09).
- Compressed bytes: 58,502,238.
- Pinning: exact size, last-modified time and sha256 for every file in `scripts/pinned_files_2022.tsv`. A mismatch is fatal in both download and verify.
- License: U.S. Government public domain. The NWS disclaimer (https://www.weather.gov/disclaimer) says: "The information on National Weather Service (NWS) Web pages are in the public domain, unless specifically noted otherwise, and may be used without charge for any lawful purpose so long as you do not: 1) claim it is your own, 2) use it in a manner that implies an endorsement or affiliation with NOAA/NWS, or 3) modify its content and then present it as official government material."
- NDBC is an NWS office, and its own disclaimer URL redirects to the NWS disclaimer.
- Access is anonymous HTTPS. The data holds no personal information.

## Shape and conversion

Each natural record is one station-year swdir file. A retained sample is the `rows × 47` grid of alpha1 values, written row-major as stored, in little-endian uint16.

**Parsing**
- The first `#` line must carry exactly the canonical 47 band labels, `.0200` through `.4850` Hz.
- Every data row must have 5 date/time tokens (year 2022) plus 47 tokens of the form `N` or `N.0`, with value in 0..360 or 999.
- A file that violates any of these is excluded whole.

**Missing values**
- The 999 sentinel would be kept verbatim. Files with 50% or more 999 values would be excluded.
- 999 does not appear in any 2022 file.

**Short files**
- Files with fewer than 1,000 rows are excluded. Only `41025d2022.txt.gz` (634 rows) is affected.

**Native artifacts, kept as stored and documented**
- *North convention.* 88 stations write directions as 0..359. Fourteen stations write 1..360, with north as 360 and no 0: 41008, 44005, 44027, 46035, 46060, 46061, 46070, 46073, 46076, 46077, 46080, 46081, 46082 and 46083.
  - These stations all report at minute :00 instead of :40.
  - 44027 and 46076 switch convention partway through the year.
- *Uneven time axis.* Many stations add half-hourly records at :10 for part of the year. Timestamps are strictly increasing and never duplicated.

Values need 9 bits, so uint16 is the honest native width.

## Accepted output

- Source files validated: 102
- Files excluded: 1 (short_year, 634 rows)
- Primary samples: 101
- Primary values: 37,498,339
- Primary bytes: 74,996,678
- Minimum sample: 48,128 values (42003, 1,024 rows)
- Median sample: 408,759 values
- Maximum sample: 509,997 values (46086, 10,851 rows)
- Distinct values: 360 per sample, 361 in the union (0..360)
- 999 sentinels: 0
- Strict v2: OK
  - Nearest family: `local:covertype_uci:cov_col_02`, fdist 0.073, d_bf 8.25%, c_top3 8.25%
  - best_bf 2.23, top operation `zl.delta_int`, gap_pct 0.0
  - No redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

**Gate.** `python3 tools/autocollect/gate.py staging/noaa_ndbc_swdir_wave_direction_alpha1_u16` passed with no warnings.

**Verify.** I ran `verify.sh` myself, and it ended with "verify ok samples=101 values=37498339 bytes=74996678 ... excluded={'short_year': 1}". The verifier uses its own float-based parser. It re-derives every sample byte-for-byte and every exclusion reason, and checks index fields, degeneracy and manifest totals.

**Local build.** `build.sh` reads only `.data/downloads`. The download log shows files=102 and bytes=58,502,238.

**Bytes.** I decoded samples with `struct` from `/tmp/autocollect/<id>/`:
- Every file size equals 2 × 47 × rows.
- The high byte is only 0 or 1.
- The count of 0 roughly matches the counts of 1 and 359, so 0 is not a fill value.
- Parity is 0.50 and mod-5 is 0.20, so there is no coarse quantization.
- Circular mean resultant length is about 0.02 in the lowest bands and 0.5-0.95 in energetic bands.
- The median circular difference between adjacent bands is 8-17°.
- No duplicate sample hashes. Across 797,837 rows, 0 rows repeat within a sample and 0 rows are identical across stations.

**Conventions and cadence.** I checked the raw files:
- The 1..360 stations all report at :00.
- The extra :10 rows are half-hourly reporting.
- Statistics are the same across conventions and cadences, so there is no regime break.

**Rights.** I opened the NWS disclaimer myself. The NDBC disclaimer URL redirects to it.

**Novelty.** `novelty.py` crashed on a malformed bracketed URL somewhere in the corpus (a tool bug). I ran it through a /tmp wrapper that skips unparseable URLs.
- Only sibling NDBC paths match: stdmet and swden in `datasets/`, and dart and stdmet_wind in `staging/`.
- `--type`, `--instrument` and `--archive` each returned 0 matches.
- `attempts/dataset_status.tsv` has no NDBC rows.
