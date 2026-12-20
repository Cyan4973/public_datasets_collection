# NOAA NDBC Historical ADCP Current Speed per Depth Bin (0.1 cm/s), Fine-Bin Profilers, UInt16

Horizontal ocean current speed measured by NDBC acoustic Doppler current
profilers (ADCPs). The `adcp/` archive covers moored buoys on the Atlantic,
Gulf, Pacific and Great Lakes coasts and deep Gulf of Mexico platforms. This
recipe keeps the fine-bin profilers only (see below). NDBC publishes each profile as `DEPnn DIRnn SPDnn` triplets
(bin depth m, direction degT, speed cm/s with one decimal). This recipe keeps
**only the speed**, stored as the exact integer number of tenths of cm/s in
little-endian `uint16`. Each sample is one station-year file, with values in
time-major, bin-minor order. Scope is **ADCP profile rows (2 or more bins)**
on the native 0.1 cm/s lattice. Single-depth point current-meter rows are dropped,
and station-years published only in whole cm/s, or only as speeds computed
from integer cm/s velocity components, are excluded. Only the
**fine-bin regime** is emitted: profilers with 0.5-4 m bins on Atlantic and
Gulf shelf buoys, Great Lakes buoys and a few coastal stations. Long-range
ADCPs with 8-48 m bins (deep Pacific buoys, deep Gulf platforms) are
excluded as a separate regime.

- Source: <https://www.ndbc.noaa.gov/data/historical/adcp/> (`<station>a<year>.txt.gz`)
- Format: <https://www.ndbc.noaa.gov/faq/measdes.shtml> (Ocean Current Data)
- License: U.S. Government public domain (NOAA NDBC, 17 U.S.C. 105). The NDBC
  disclaimer (<https://www.ndbc.noaa.gov/disclaimer.shtml>) redirects to the
  NWS disclaimer, which is blocked from the probing network. The NWS page says
  "The information on National Weather Service (NWS) Web pages are in the public
  domain, unless specifically noted otherwise ...". The accepted
  `noaa_ndbc_stdmet_historical`, `noaa_ndbc_wave_spectral_density_f64` and
  `noaa_ndbc_swdir_wave_direction_alpha1_u16` recipes rely on the same basis.

## Scope

- All 771 files in `adcp/` listed on 2026-12-20: 167 stations, file years
  1994-2025, 299,090,182 bytes. Names, exact sizes and Last-Modified times are
  pinned in `scripts/pinned_files_adcp.tsv`. sha256 is pinned for the 17 files
  fetched while probing; `-` marks not-yet-pinned sha256.
- Not used: `adcp2/`. It has 13 files from 2010-2013 in a different
  per-bin-row format with QC columns (`I Bin Depth Dir Speed ErrVl VerVl
  %Good...`), and its stations overlap `adcp/`.
- Station prefixes (file counts): 41 (112), 42 (218, Gulf buoys and
  platforms), 44 (94), 45 (106, Great Lakes), 46 (192), 51/52 (32), plus a few
  C-MAN/coastal codes (ss, mb, fg, oc, 48).
- Realized after filtering: 213 station-years from 38 stations (see
  "Realized build").
- One primary series, `adcp_current_speed_fine_bins_tenth_cms_u16`. One
  auxiliary series, `adcp_bin_depth_dm_u16`, holds the bin depth of each
  kept speed (alignment only).

## Format facts found while probing (2026-12-20)

- Headers since 2005 are `#YY MM DD hh mm DEP01 DIR01 SPD01 ...` plus a
  `#yr mo dy hr mn m degT cm/s ...` units line. Older files use
  `YYYY MM DD HH DEP01 ...` with **4** date/time columns (no minutes), or
  `YYYY MM DD hh mm` without `#`.
- **The header bin count is not the row bin count.** Most headers list 20 bins.
  Rows hold 1..70 bins (`41008a2006`: 17 per row; `42395a2020`: 70; `41052a2013`:
  39), and within one file the count can vary from row to row (`41036a2007`
  mixes 1-bin and 21-bin rows). Bins per row are taken from the row length:
  `(tokens - ntime) / 3`.
- Missing speeds are written `999.0` (also `999`/`MM` accepted). `99.0` occurs
  as a genuine speed and is kept.
- Many stations publish single-bin rows only (e.g. `42043`-`42051`,
  `44062`/`44063`, `46087`/`46088`, `4623x`-`4628x`, `411xx`). These are
  single-depth point current-meter series at 10-30 min cadence, a different
  instrument and generation process from an ADCP profile. Some profile files
  also time-interleave 1-bin rows with the profiles: `41036a2007` alternates
  :30 21-bin profiles with :00 2 m point rows, and `44013a2010` has 5,746
  1-bin rows at 1.6 m against 362 17-bin profiles. All single-triplet rows
  are dropped (see Policy).
- An older processing chain (2007-2009 41xxx files, among others) publishes
  integer DEP, 10-degree DIR and whole-cm/s SPD. These station-years are on a
  1 cm/s lattice and are excluded.
- A third chain (42013a2008-2013, 42021a2008-2010) publishes speed computed
  from integer cm/s u/v components: every value equals
  `round(10*sqrt(a^2+b^2))` for integers a, b. Raw 42013a2011 rows read
  `DIR 90 SPD 7.0` = (7,0) and `DIR 101 SPD 5.1` = (5,-1). In 0-10 cm/s
  this set covers only 42% of the tenths codes. Normal files put 45-51% of
  their values in that band on the set; these 9 files put 100% there, in
  every speed band. They are excluded (`component_lattice`).
- Probe stats (16 files, before the profile-only repair): 0.1 cm/s lattice, max 322.6 cm/s, 2-87% of values
  > 255 per file, order-0 entropy 7.2-11.0 bits, zlib ratio 1.4-2.1.
- Strict v2 probe on those 16 files (pre-repair; 7 of the 12 files it
  sampled were point series) (`zlsim.py gate` on a throwaway
  manifest): verdict **OK**, not redundant. Nearest family
  `tr_ood:lcl_std_household_halfhourly_wh_u16` (fdist 0.167, d_bf 0.064,
  c_top3 0.110). The next nearest, `opendata_bcn_xarxasoroll_laeq_1min_ddb_u16`
  (fdist 0.180, d_bf 0.027, c_top3 0.049), fails only on fdist. This margin is
  small.

## Policy (identical in build and verify)

- Header: `YY|YYYY MM DD hh|HH [mm]` then `DEPnn DIRnn SPDnn` in order, else
  the file is excluded (`header`). Some archive files have no header line at
  all (e.g. `41036a2008`, which also interleaves 1-bin point-meter rows with
  21-bin ADCP rows). `download.sh` accepts these with a WARN (first line is
  an NDBC data row) and they are excluded here as `header`; only payloads that
  are neither a header nor a data row (HTML error pages etc.) are fatal.
- Each data row must be date/time digits plus whole triplets, else the file
  is excluded (`row_shape`).
- Point-meter rows: a row with exactly one triplet is a single-depth point
  current-meter record. It is dropped whole before its tokens are checked.
  Its slot is not counted as a missing speed, and it is counted in the index
  field `point_rows_dropped` and in `dropped_point_rows` in ingest_stats.json.
  Rows with 2 or more triplets are kept, including the 2-5-bin `ssbn7`
  files. A file with no such rows is excluded (`point_meter`).
- Triplet cross-check (profile rows): DIR must be an integer 0..360 or 999/999.0/MM, and DEP
  a non-negative decimal or 999/999.0/MM, else the file is excluded (`triplet`).
- SPD: 999, 999.0 and MM are dropped per value. Any other token must be `N`
  or `N.d`, and its value is `int(N)*10 + d`, which must be <= 65535, else the
  file is excluded (`speed_token`).
- Then, in order: files with fewer than 1,000 valid speeds in profile rows
  (`short_record`), files whose kept speeds are all multiples of 10, i.e.
  whole cm/s only (`coarse_lattice`), files whose every kept speed comes from
  integer cm/s components (`component_lattice`, below), and files with fewer
  than 16 distinct speeds (`degenerate`) are excluded.
- `component_lattice`: a file is excluded when EVERY kept speed v (integer
  tenths of cm/s) equals `floor(10*sqrt(a^2+b^2) + 0.5)` for some integers
  a, b >= 0. Exact integer test: v = 0 always qualifies; v >= 1 qualifies iff
  some n with `ceil((2v-1)^2/400) <= n <= ceil((2v+1)^2/400) - 1` is a sum
  of two squares. No ties are possible because (2v+1)^2 is odd. The build
  checks n by searching a in 0..isqrt(n); verify uses Fermat's
  prime-factorisation criterion. Both were checked against brute-force
  enumeration for v <= 3000. The scan stops at the first non-qualifying
  value. Realized: exactly 9 files. The next-highest file, 42080a2007
  (99.69% qualifying, because the set is dense above ~30 cm/s), is kept.
- Regime restriction. Bin spacing is the lower median, over all kept profile rows,
  of `|round(DEP[b+1]*10) - round(DEP[b]*10)|` for adjacent bins of one
  row whose DEP tokens are both present and differ. It is taken from DEP
  whether or not SPD is missing. Rows may run shallow-to-deep, or
  deep-to-shallow as in some 2023-2024 42xxx files, so the absolute step is
  used.
  - A file with spacing > 60 dm is a long-range ADCP and is excluded
    (`coarse_bins`).
  - A file with no step at all would be excluded (`bin_spacing`); none is.
  - Realized spacings are 5-40 dm (kept) and 80-480 dm (excluded), with
    nothing in between. No station has files on both sides.
  - Why only one regime: Strict v2 rates the 312-file mix of both regimes
    as **redundant (WEAK)** against
    `opendata_bcn_xarxasoroll_laeq_1min_ddb_u16` (fdist 0.136, d_bf
    0.026, c_top3 0.058). As two primary series, fine-bin and coarse-bin
    are flagged as sibling clones (fdist 0.102, d_bf 0.020). The fine-bin
    regime is the larger and is kept.
- Auxiliary depth: `round(DEP*10)` dm, or 65535 if DEP is missing or
  >= 6553.5 m.
- Exclusions are written to `filtered/<id>/ingest_stats.json`. `verify.sh`
  re-derives every sample and every exclusion with an independent parser.

## Realized build (2026-12-20, after the component_lattice repair)

- 213 of 771 files emitted, 38 stations, years 2002-2025, 40,605,065 speeds,
  81,210,130 primary bytes. The auxiliary series has the same size. Sample
  sizes run from 5,536 B to 2.89 MB, median 135,753 values. 1,184,575 missing
  speed slots in profile rows were dropped. 15,792 single-triplet point rows
  were dropped from 15 of the emitted files (e.g. 41036a2007, 44013a2010,
  45166a2017, 44029/44030/44033/44034a2025).
- Bytes by station group:

  | Group | Files | Bytes |
  |---|---|---|
  | 45xxx Great Lakes | 70 | 35.1 MB |
  | 42xxx Gulf shelf buoys (42013/22/23/24/26/36/80/85; 1 m bins, up to 60 bins) | 64 | 22.8 MB |
  | 41xxx Atlantic | 65 | 22.7 MB |
  | 44xxx | 7 | 0.27 MB |
  | 46027, 46107 | 4 | 0.20 MB |
  | mbla1 | 3 | 0.06 MB |

- Excluded (558):
  - 413 `point_meter`: no row has 2 or more triplets.
  - 90 `coarse_bins`: long-range ADCPs. These are 46xxx Pacific buoys,
    42002/42038/42041, 42360, 42395, 46128 and ssbn7.
  - 16 `coarse_lattice`: whole-cm/s files, e.g. 41024/41029/41030/41033/41038
    2007-2009, 45165 2014-2015, 46233a2007 and ocpn7a2008.
  - 9 `component_lattice`: 42013a2008-2013 and 42021a2008-2010 (482,565
    values, 965,130 bytes per series). 42021 drops out entirely; 42013
    keeps 2015-2025.
  - 15 `speed_token`: a single SPD above the uint16 range (6553.5 cm/s),
    e.g. `9999.0`, `18637.1` or `14300.0`. Nine of these files are Great
    Lakes 45026 years (2014, 2016-2023); the others are 42024a2009,
    42067a2019/2020, 45165a2018 and ssbn7a2012/2017. Such a token excludes
    the whole file; it is not dropped per value.
  - 8 `header`: header-less 2008 files.
  - 5 `short_record`.
  - 2 `triplet`: negative DEP, in 42360a2011 and ocpn7a2009.
  - 0 `degenerate` and 0 `bin_spacing`.
- Spikes below the cap are kept as published: 560 values exceed 500 cm/s,
  in 11 files, with a maximum of 6400.0 cm/s (Great Lakes, e.g.
  45029a2013). No plausibility filter is applied.
- Some calm-water files (e.g. Great Lakes) never exceed 25.5 cm/s, so
  `frac_above_255` is 0 for them. Others reach 99.5%.
- Strict v2 (`zlsim.py gate`) on this 213-file output: verdict **OK**, not
  redundant, with no sibling, fill or interleave warnings. Own ratio 2.19,
  top op `zl.delta_int`, gap -4.16%.
  - Nearest: `tr_ood:census_pums_person_weight_u16` (fdist 0.141, d_bf
    0.047, c_top3 0.047). It is within both the fdist and the d_bf
    thresholds, but its gap is -0.85% against -4.16%, so the pair is not
    gap-compatible and is not a clone. The margin is thin.
  - Next: `opendata_bcn_xarxasoroll_laeq_1min_ddb_u16` (fdist 0.256, d_bf
    0.021, gap +0.13%).

## Outputs

- `samples/<id>/adcp_current_speed_fine_bins_tenth_cms_u16/<station>a<year>.bin` (primary)
- `samples/<id>/adcp_bin_depth_dm_u16/<station>a<year>.bin` (auxiliary,
  same length)
- `index/<id>/samples.jsonl`: standard fields plus `role`, `station_id`,
  `year`, `rows`, `time_columns`, `header_bins`, `max_row_bins`,
  `missing_speed_slots`, `off_year_rows`, `point_rows_dropped`, `bin_spacing_dm`, `min`, `max`, `sha256`, and for the
  primary rows `distinct_values` and `frac_above_255`.

## Run

```bash
bash staging/noaa_ndbc_adcp_current_speed_tenth_cms_u16/download.sh
bash staging/noaa_ndbc_adcp_current_speed_tenth_cms_u16/build.sh
bash staging/noaa_ndbc_adcp_current_speed_tenth_cms_u16/verify.sh
```

## Caveats

- Regimes: high-frequency shelf and lake ADCPs (0.5-4 m bins, at most
  ~100 m deep) and long-range ADCPs (8-48 m bins down to ~1,500 m, Loop
  Current speeds up to ~300 cm/s) report the same quantity, unit and
  lattice, but differ in vertical resolution and depth range. Only the
  fine-bin regime is emitted. The split uses the measured bin spacing, not
  the station ID: the 42022-42026 Gulf shelf buoys have many bins but 1 m
  spacing, so they are fine-bin. 42360 is a deep platform with 20-48 m
  bins, so it is coarse-bin. Single-bin
  point-meter series are excluded as a different generation process.
- Published fault values are kept as published (no plausibility filter):
  4634.1 cm/s x226 in 42013a2016, 799.9 cm/s x73 in 45026a2011/2012 (6 and
  67), and 2013.x cm/s values (15) in 45161a2013.
- Relation to existing recipes: `zenodo_adcp_pd0_i16` holds raw RDI PD0
  earth-frame velocity *components* (mm/s, signed) from a single deployment.
  This recipe holds the NDBC-published speed *magnitude* profile across 38
  stations. Same broad modality (ADCP), different quantity and source.
  `noaa_ndbc_swdir_*`, `noaa_ndbc_stdmet_historical` and
  `noaa_ndbc_wave_spectral_density_f64` use other NDBC folders.
  Direction (DIR) is deliberately not emitted.
- Dropping missing bins means profile positions are not fixed-stride. The
  auxiliary depth series restores alignment.
