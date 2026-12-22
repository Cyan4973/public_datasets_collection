# NASA InSight SEIS VBB U-axis velocity counts on Mars (XB.ELYSE.02.BHU, 20 sps), int32

Native int32 digitizer counts from the InSight SEIS Very-Broad-Band (VBB)
seismometer on the surface of Mars. The channel is FDSN network `XB` (2016),
station `ELYSE`, location `02`, channel `BHU`. It is the VBB oblique U-axis
velocity output in science mode at 20 samples/s, with an overall sensitivity
of 8.62622e10 counts per m/s at 0.1 Hz. Each sample is one contiguous run of
one UTC day.

- Source: NSF EarthScope FDSN web services (`fdsnws-station`,
  `fdsnws-dataselect`), which serve the InSight SEIS archive of network XB 2016.
  Network DOI [10.18715/SEIS.INSIGHT.XB_2016](https://doi.org/10.18715/SEIS.INSIGHT.XB_2016).
- License: **CC BY 4.0.** The DataCite record of the DOI ("SEIS raw data,
  Insight Mission"; publisher IPGP, JPL, CNES, ETHZ, ICL, MPS, ISAE-Supaero,
  LPG, MFSC; creator InSight Mars SEIS Data Service, 2019) has
  `rightsList = Creative Commons Attribution 4.0 International`
  (`rightsIdentifier cc-by-4.0`). `download.sh` re-fetches the record and fails
  if that statement is gone.
- Citation: InSight Mars SEIS Data Service (2019). *SEIS raw data, Insight
  Mission.* IPGP, JPL, CNES, ETHZ, ICL, MPS, ISAE-Supaero, LPG, MFSC.
  https://doi.org/10.18715/SEIS.INSIGHT.XB_2016
- Scope: 46 UTC days, 45 on an even grid from March 2019 to June 2022 plus the
  named S1222a day (2022-05-04). Realized output (build 2026-12-21): 48
  samples, 79,450,224 int32 values, 317,800,896 bytes. Two days
  (2019-03-02, 2020-10-19) each have one data gap and give two samples.
  The other 44 days give one full-day sample each (1,727,987..1,728,000 values).
  No day was dropped, and no duplicate or overlapping record was found.
- Output: one primary series, `insight_seis_vbb_velocity_bhu_20sps_counts_i32`.

## Homogeneity

The output is one sensor axis (VBB U), one channel and location (02.BHU,
science mode, 20 sps), one unit (raw counts at one constant sensitivity: all
346 channel epochs list the same description, scale and rate), on one
instrument. The following are deliberately left out:
- the sibling VBB axes BHV and BHW, which are statistically the same regime
  and would be clones
- the 100 sps `00.HH*` stream and the 03/07/08 decimated streams
- the low-gain channels and the short-period (SP) channels

## Width honesty

This is the main weakness of the family, stated plainly. The datalogger word
is a 24-bit-ADC count carried as int32, but ordinary sols use only about 16
of those bits:

- In the 48 one-minute probe windows of each pinned grid day, values sit in
  -22,785..+38,152. Only a few days pass ±2^15, and those only briefly.
- Three full days were decoded at authoring time (`observed_pins_2026-12-21.tsv`):

  | day | values | min | max | outside int16 |
  |---|---|---|---|---|
  | 2019-07-28 | 1,728,000 | -25,428 | +25,450 | 0 |
  | 2021-04-09 | 1,727,995 | -16,596 | +26,169 | 0 |
  | 2022-05-04 (S1222a) | 1,727,998 | -1,556,852 | +1,592,707 | 13,689 |

- The other catalogue-large marsquakes are small on BHU. One-hour or
  two-hour windows around S0173a, S0235b, S0325a, S0976a, S1000a and S1094b
  peak at only -5,203..-14,821 counts. That is below the daytime wind noise,
  so adding named event days would not change the picture, and none were
  added.

Realized full build (all 48 samples, from `samples.jsonl`):

- 37 of 48 samples lie entirely inside int16.
- 11 samples have values outside int16, 15,214 values in all (0.019% of the
  79.45 M values):

  | day | min | max | outside int16 |
  |---|---|---|---|
  | 2022-05-04 (S1222a) | -1,556,852 | +1,592,707 | 13,689 |
  | 2022-02-26 | -175,540 | +155,050 | 1,282 |
  | 2019-09-19 | -41,848 | +119,844 | 191 |
  | 2020-04-01 | -121,603 | +153,997 | 28 |
  | 7 other days | | up to +56,877 | 1 to 5 each |

- The gate's own value scan, which reads a subset, saw only -20,636..+28,852
  and warns "possible hollow width". That warning is accurate for the bulk of
  the data, and this section states it.

The series is native int32, not a widened stream: int16 cannot hold S1222a
(±1.6e6), and the instrument's range is 24 bits. Still, on all but a handful
of days the upper two bytes are sign extension. Expect
`values_outside_int16` (recorded per sample in the index) to be zero or tiny
on most samples. S1222a is the only day picked by name. The other 45 days
come from the fixed grid, so the range is not cherry-picked.

## Selection (`discover.sh`, `selection.tsv`, `probe_report.txt`)

The fdsnws availability service is retired. The 346 channel epochs are only a
coarse guide: for example, one epoch runs from 2022-12-13 to 2023-12-31 with
no data, and spring 2019 is listed but mostly empty. Days were therefore
probed directly:

1. Grid: 50 days, `2019-03-01 + round(i*1217/49)` for i = 0..49, through
   2022-06-30, plus the named day S1222a 2022-05-04.
2. For each slot, one dataselect POST asks for 48 one-minute windows (one
   every 30 minutes) on the grid day. If that fails, it tries the next day,
   up to grid day + 9. A day passes if at least 90% of its windows hold at
   least 90% of their 1,200 samples.
3. Result (2026-12-21):
   - 40 grid days pass as is.
   - 5 pass on a substitute day: g00 +1, g08 +3, g24 +2, g47 +7, g48 +4.
   - The S1222a day passes.
   - Five slots have no qualifying day in their 10-day window and stay empty:
     g01–g03 (2019-03-26..2019-05-24; dataselect returns HTTP 204 or only
     scattered minutes), g42 (2022-01-07..16, when the lander was in safe mode during a regional dust storm), and
     g49 (2022-06-30..07-09, late mission, power declining).

## Decode (`scripts/insight_bhu_mseed.py`, pure standard library)

- Each record is checked for the following:
  - stream `XB.ELYSE.02.BHU`
  - exactly 20 sps from the SEED factor/multiplier pair
  - a blockette 1000, found by walking the blockette chain from the offset at
    header byte 46. Records carry blockette 1001 first (at byte 48) and
    blockette 1000 second, so byte 52 is the 1001 timing quality (99), not the
    encoding.
  - encoding 11 (Steim2), or 3 (int32) if it ever occurs. Anything else is
    fatal.
  - word order 1 (big-endian)
  - for Steim2, the reverse integration constant (Xn) must match the last
    decoded sample
- Record start times are integer microseconds: the header time, plus the
  blockette 1001 microsecond offset, plus any unapplied time correction.
- Records are sorted by start time. Exact duplicates, and records that overlap
  the run built so far, are dropped and counted.
- A record extends the current run while its start lies within half a sample
  (25 ms) of the predicted start. Otherwise a new run begins.
- Runs are trimmed to samples timed in [day, day + 1). A run is kept if it
  holds at least 72,000 values (1 h), at least 256 distinct values, and no
  value covers more than 50% of it.
- A day contributes samples only if its kept values reach 80% of 1,728,000.
- Values are written as little-endian int32, with no scaling, detrending or
  filtering.
- Self-test: synthetic records laid out like the archive's (blockette
  1001+1000 chain), covering all 7 Steim2 packing types, 30-bit jumps, an
  int32 record, sub-sample jitter, blockette 1001 microseconds, gap, duplicate
  and overlap handling, reordering, and trimming at both day ends. It also
  checks rejection of corruption, foreign channels, 100 sps and Steim1.

## Scripts

- `download.sh` runs the self-test and fetches the channel listing, checks it
  (`check-station`), and fetches and checks the DataCite license record. It
  then makes one dataselect GET per pinned day (`curl --retry 10
  --retry-all-errors --speed-limit 1024 --speed-time 120`, no hard time
  limit). Each payload is decoded in full (`inspect`) before it is kept. HTTP
  204/404 is stored as an empty no-data marker; any other status is fatal.
  Payload hashes are written to `mseed.sha256`.
- `build.sh` decodes the local payloads into samples and writes the following:
  - `samples.jsonl`, the sample index, with per-sample min/max, distinct
    values, dominant fraction, clipped values, values outside int16 and
    maximum identical run
  - `ingest_stats.json`, the per-day statistics
  - `selection_pins.tsv`, the per-day kept values and payload sha256
- `verify.sh` re-decodes every payload independently and compares the sample
  bytes and index fields. It re-applies the minimum-length, degenerate-run and
  day-coverage rules, checks that the sample directory matches the index, and
  checks that the manifest totals match the realized output.

## Novelty

Mars seismology is a new modality for the 32-bit corpus. The only other
planetary seismometer recipes are the two 8-bit Viking 2 SEIS recipes (1976) and the Apollo PSE
recipe `earthscope_xa_apollo_pse_lunar_seismogram_i16` (16-bit). The nearest
32-bit relatives are the Earth broadband `seismic_waveform_i32` family and the
other EarthScope `*_counts_i32` families, which use the same FDSN decode path
but measure different instruments and environments. The scout's Strict v2
pre-screen on four 4-hour windows put the nearest 32-bit family at fdist
0.452 (`earthscope_4p_mt_magnetic_field_counts_i32`). The Earth seismic family
was not among the six nearest.

At authoring time, `zlsim.py gate` (Strict v2) was run on the three full days
above, from a scratch build outside `.data/`. Verdict OK:
- best_bf 3.66, top op `zl.delta_int`, production gap -0.2%.
- The nearest family is `cod_iucrdata_shelx_hkl_intensity_centi_i32` at fdist
  0.204 (d_bf 0.226, c_top3 0.280), not a clone.
- Next come `encode_rnaseq_star_bam_template_length_i32` (0.285),
  `ourairports_elevation_ft` (0.343), the CL51 ceilometer codes (0.348) and
  BioSemi EEG counts (0.436).
- The EarthScope Hyperion infrasound family is at 0.494. No Earth seismic
  family is among the 10 nearest.

Build phase (2026-12-21), `zlsim.py gate` on the full 48-sample output:
verdict OK, no redundant series, no sibling clones, no fill or interleave
warnings.
- best_bf 3.47, top op `zl.range_pack`, production gap -1.2%.
- Nearest: `cod_iucrdata_shelx_hkl_intensity_centi_i32` at fdist 0.213 (d_bf
  0.170, c_top3 0.122).
- Then `encode_rnaseq_star_bam_template_length_i32` 0.307,
  `ourairports_elevation_ft` 0.326, CL51 ceilometer codes 0.367, BioSemi EEG
  counts 0.427 (d_bf 0.007), `geonames_dem_i32` 0.441, SDO AIA synoptic 0.447.
- Hyperion infrasound is at 0.494. No Earth seismic family is among the
  nearest.
- The `zl.range_pack` top op is consistent with the narrow effective range
  described under "Width honesty".

## Caveats

- Sample count and size in `manifest.toml` match the realized build (48
  samples, 317,800,896 bytes). `verify.sh` checks this.
- Pins: `expected_values` in `selection.tsv` is pinned for all 46 days. The
  values come from the first build's `selection_pins.tsv`, and the three
  authoring-time decodes agree with it. Payload sizes and sha256 values from
  the driver's 2026-12-21 download are recorded in
  `observed_pins_2026-12-21.tsv`, 268,597,760 bytes of miniSEED in all. They
  are not enforced, because the service may repack records without changing
  the samples. The three authoring-day hashes matched across two independent
  fetches. The decoded value counts are the enforced pin.
- The probe sees only 48 minutes per day. A pinned day can still lose coverage
  between windows, and is then dropped at build time by the 80% rule.
