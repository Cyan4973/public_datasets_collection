# USGS Los Planes MALA GX450 HDR raw 32-bit GPR profiles (int32)

Raw ground-penetrating-radar profiles recorded with a MALA GX controller and a
GX450 HDR (450-MHz, shielded, high-dynamic-range) antenna. They come from the
USGS data release:

> White, E.A., Sorenson, J.R., Mack, T.J., Cassassuce, F., Lim, C., and
> Lane, J.W. Jr., 2025, *Ground-Penetrating Radar for Depth to Bedrock in
> Select Watersheds near Los Planes in Southern Baja California Sur, Mexico*:
> U.S. Geological Survey data release, https://doi.org/10.5066/P15NWH3K
> (ScienceBase item `68264839d4be024c53ba49a7`).

License: **CC0 1.0**. The item JSON `rights` field reads "This work is marked
with the Creative Commons Zero v1.0 Universal (CC0-1.0) public domain
dedication". The FGDC `useconst` reads "These data are marked with a Creative
Common CC0 1.0 Universal License. These data are in the public domain and do
not have any use constraints." `download.sh` re-checks both statements.

## Run

```bash
bash staging/usgs_sciencebase_mala_gx_hdr_gpr_rd7_trace_i32/download.sh   # ~118 MB
bash staging/usgs_sciencebase_mala_gx_hdr_gpr_rd7_trace_i32/build.sh
bash staging/usgs_sciencebase_mala_gx_hdr_gpr_rd7_trace_i32/verify.sh
```

## What is emitted

The series `gx450_hdr_gpr_raw_trace_i32` has one sample per `DAT_NNNN.rd7`
profile: 32 profiles in the WS* watershed folders, 106,523,928 bytes and
26,630,982 values in total. Each sample is the `LAST TRACE × SAMPLES` matrix,
stored trace-major as little-endian int32. Each trace holds 482 samples over a
94.14 ns window, and traces are triggered every 10 cm by an encoder wheel. The
values are the raw digitizer counts, written without any processing. The
published processing (dewow, time-zero, gain, filtering in ReflexW) is **not**
applied. Each output file is byte-identical to its zip member.

Realized build (2026-12-20): 32 profiles from four watershed folders (WS1: 4,
WS2: 13, WS3: 5, WS4: 10), 55,251 traces in total, 179 to 7,133 traces per profile. All
32 RAD headers agree on GX450 HDR, 482 samples and a 94.140625 ns window.
15,926 values (0.06 %) are INT32_MIN (saturation), and two profiles also reach
INT32_MAX. These are kept as recorded.

Checks per profile (build, download and verify):
- the `.rad` sibling exists, and its `ANTENNAS` field starts with `GX450 HDR`
- rd7 size = `4 × SAMPLES × LAST TRACE`. `LAST TRACE` is the trace count:
  DAT_0651 has 482 × 2381 × 4 = 4,590,568 B, which equals the member size
- all profiles share one geometry (SAMPLES, TIMEWINDOW, FREQUENCY)
- the profile is not constant, no trace is constant, ≥ 90 % of traces are
  distinct, and the peak |value| is ≥ 2^24 (the upper bytes are really used)

## Exclusions and homogeneity

- The `.rd3` files are 16-bit copies, exactly `rd7 >> 16` in the probe. They
  are never emitted. Also excluded: `.rad` (header text), `.cor` (GNSS
  positions), `.mrk` (markers) and `.srd`.
- Only one antenna is used. The companion USGS release for the Quashnet River,
  MA (GX160 HDR, item `6968fedcd4be0249f340d810`) has a different wavelet
  period, trace length and time window. It is left out on purpose and could
  become a separate family.
- In the probed profile DAT_0651, 256 of 1,147,642 values (0.022 %) equal
  INT32_MIN, which is receiver saturation in the direct wave. They are kept
  as recorded.

## Novelty

These are the first MALA rd7 / HDR 32-bit GPR data in the corpus. The nearest
families are `zenodo_gpr_rd3_i16` (16-bit MALA ProEx rd3, 800 MHz, Svalbard
snow) and `nasa_pds_sharad_radargram_f32` (orbital sounder, processed float).
