# Cloudnet Neumayer MiniMPL raw co-pol photon count rate (float32)

Raw co-polarized 532 nm photon count rates (`channel_2`, counts/us) from the
single AWI Droplet MiniMPL polarization micro pulse lidar (serial 5081) at
Neumayer Station III, Antarctica. The files come from the ACTRIS Cloudnet
raw-files archive. Each sample is one complete hourly `.mpl` raw file decoded
to an N x 2000 float32 matrix: rows are 30-s profiles of 75,000 shots, and
columns are 100 ns / 15 m range bins from 0 to 30 km. Values are stored
exactly as the instrument wrote them, before any dead-time, afterpulse,
overlap, range or background correction.

- Source: https://cloudnet.fmi.fi/ raw-files API (`instrument=minimpl`, site
  `neumayer`, instrument uuid `f997d051-867a-43ed-a62f-c713557795c5`)
- License: CC BY 4.0. docs.cloudnet.fmi.fi states: "Cloudnet data is licensed
  under a Creative Commons Attribution 4.0 international licence." Credit
  ACTRIS Cloudnet and AWI (instrument owner).
- Scope: the 12 UTC file of the first available day in every weekly slot
  from Monday 2024-01-01 to the slot starting 2026-12-14. That gives 155
  files, covering about three Antarctic polar-night and polar-day cycles. No
  MiniMPL data exists on Cloudnet before 2023-12-24. 151 files are full hours
  (120 profiles). 4 are partial hours (119, 110, 104 and 93 profiles), kept
  as natural shorter records.
- Output: 155 samples, 37,092,000 float32 values, 148,368,000 bytes. The
  median sample is 240,000 values (960,000 B).
- Download: 299,758,998 bytes (155 files of up to 1,939,560 B), plus 155
  small API records.

## Files

- `discover.sh`: documents how `sources.tsv` was resolved. It fetches one
  raw-files listing with `filenameSuffix=_12.mpl`, then runs
  `minimpl.py select`. It is not part of the download path.
- `sources.tsv`: the pinned slot, date, uuid, filename, size and md5 of each
  file. It is itself pinned by SHA-256 in `scripts/minimpl.py`.
- `download.sh`: re-checks each file's API record (identity, size, md5;
  this also serves as the liveness check), then fetches each file whole. The
  endpoint ignores HTTP Range, so there is no `-C -`. A file is accepted only
  if its size and md5 match and it decodes fully.
- `build.sh` / `verify.sh`: decode, emit and independently re-derive the
  samples (see below).
- `scripts/minimpl.py`: pure stdlib. Subcommands are `select`, `selftest`,
  `check-meta`, `check-file`, `build` and `verify`.

## Format and conversion

The `.mpl` layout follows mpl2nc 1.4.2 `HEADER_MPL` and the Sigma MPL System
Software Manual. A file is a sequence of profile records. Each record is a
163-byte packed little-endian header followed by `channel_1[number_bins]`
(cross-pol) and `channel_2[number_bins]` (co-pol) float32 arrays. The header
holds unit, version, date and time, shots_sum, trigger frequency, energy,
temperatures, background_average and stddev for both channels,
number_channels, number_bins, bin_time, number_data_bins, first_data_bin,
system_type, header_size and weather-station fields.

This was confirmed on two probe files (2024-06-01 and 2025-01-15, 12 UTC):

- 120 records of 16,163 B
- unit 5081, version 440, data_file_version 5
- 2 channels x 2000 bins, bin_time 1e-7 s
- header_size 163, system_type 1
- shots_sum 75,000, record times 30 s apart

Build checks every record against this configuration, the pinned date, hour
12 and increasing times. It then copies `channel_2` unchanged, profile-major.
Verify reads the header fields at fixed byte offsets through a separate code
path and requires byte equality with the samples.

## Value structure (honest width note)

Every probed value of both channels is exactly `float32(k / 3735)` for some
integer k. The count rate is a photon count divided by a fixed effective
shots x bin-time product; 3735 = 37,350 x 0.1 us, which is consistent with
half of the 75,000 shots going to each polarization state, minus a few. The
values are therefore genuine instrument float32 count rates on a hidden
lattice, not dyadic integers stored as floats. The mantissa low bytes are
fully populated.

- Polar night (nm240601_12): k ranges from 0 to 160,747 (18 bits). 96% of
  values have k < 256 (far-range background of 0.001 counts/us). 2% have
  k > 65,535, in the near-field peak of 30-43 counts/us.
- Polar day (nm250115_12): k ranges from 3185 to 155,630. The sky background
  keeps every value at 0.85 counts/us or more.

Build records `off_lattice_count`, `k_min`, `k_max`, `frac_k_lt_256` and
`frac_k_gt_65535` for every sample in the index. It does not use them to
reject anything.

Realized over all 155 samples (build of 2026-12-20):

- 0 off-lattice values. All samples have shots_sum 75,000 and therefore the
  same quantum, 1/3735 counts/us. The quantum does not vary across seasons,
  but the dynamic range does.
- Maximum k per sample: 16 bits in 2 samples, 17 bits in 61 and 18 bits in 92.
- 83 of 155 samples have k_min >= 256, so their whole matrix sits above 8
  bits. The median sample has 0% of values with k < 256.
- Over all values: 31.4% have k < 256 (mostly polar-night far range), 0.46%
  have k > 65,535 and 0.19% are exact zeros.
- Distinct values per sample: median 13,427, minimum 251.

So this is not a hollow widened integer code. Polar-day hours keep every bin
hundreds to thousands of quanta above zero. Polar-night hours, however, are
dominated by small k in the far range.

Two hours have low diversity and are kept as genuine records. nm240429_12
(251 distinct values) and nm250922_12 (950) show the near-field peak over a
flat background of about 75 and 1100 quanta: the far-range return is gone,
which fits an opaque low layer or an obstructed window. The distinct-value
floor is 200, set to reject only truly degenerate output.

## Homogeneity

The recipe uses one instrument, one site, one channel (co-pol), one unit
(counts/us) and one fixed 2000-bin, 30-s configuration. All pinned file
sizes are exact multiples of the 16,163-byte record. The cross-pol
`channel_1` is a symmetric sibling of the same records and is left out. The
fixed 12 UTC hour (about local noon at 8 W) gives both polar night (sun below
the horizon, tiny background) and polar day (strong sky background) samples,
plus clouds and blowing snow throughout.

## Novelty

The nearest local family is `cloudnet_lindenberg_chm15k_beta_raw_f32`, a
range-corrected, background-subtracted, calibrated 1064 nm ceilometer
backscatter with signed noise. This recipe instead holds an uncorrected,
nonnegative 532 nm photon-counting count rate with the 1/r^2 decay and
background left in, from a different vendor, site and wavelength. A
Strict v2 probe on the two probe samples (2026-12-20) gave verdict OK:
nearest family `tr_train:air_pm25` at fdist 0.30, production gap −6.9%, and
the CHM15k family was not among the nearest neighbours. On the full
155-sample build, Strict v2 and zlsim both gave verdict OK. Nearest neighbour
`tr_train:air_pm25` at fdist 0.204 (clone threshold 0.15), then
`tr_train:air_pm10` at 0.208. Best bruteforce ratio 4.35 (top op
`zl.sparse_num`), production gap −1.03%. No sibling or fill warnings.
