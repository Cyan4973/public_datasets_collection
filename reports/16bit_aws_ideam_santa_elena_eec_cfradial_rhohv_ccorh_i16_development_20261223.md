# IDEAM Santa Elena CfRadial RHOHV and CCORH int16 development

## Outcome

Accepted `aws_ideam_santa_elena_eec_cfradial_rhohv_ccorh_i16`, built from the IDEAM Colombian weather-radar network bucket in the AWS Open Data program.

The recipe emits two per-gate signal-processor moments of the Santa Elena (9100SAN) EEC C-band dual-polarization Doppler radar, both exactly as stored in the CfRadial files:

- the co-polar cross-correlation coefficient RHOHV;
- the horizontal clutter-filter power correction CCORH.

This family is distinct from the accepted `aws_ideam_munchique_sigmet_sqi_u8`. That recipe shares the bucket but uses a different radar (Munchique), a different vendor and format (Vaisala IRIS RAW), a different quantity (SQI) and a different width (8 bits). This recipe is also the first correlation-coefficient and the first clutter-correction quantity in the corpus. The earlier 8-bit NEXRAD RHOHV attempt was rejected as a byte clone of SEVIR VIL.

## Source and rights

- Source: `s3-radaresideam` (us-east-1), `l2_data/YYYY/MM/DD/santa_elena/9100SAN-*-PPIVol-*.nc`, EEC EDGE CfRadial netCDF classic (CDF-1, uncompressed).
- Pinning: each of the 95 objects is pinned by key, S3 version id, size (49,358,028 B) and multipart ETag, sent as `If-Match` on every ranged GET (see `sources.tsv`).
- Downloaded bytes: 499,831,860. Per file that is the 73,548 B header and metadata prefix plus the two 2,593,920 B variable blocks.
- License: CC BY 4.0. `awslabs/open-data-registry` `datasets/ideam-radares.yaml` states "License: Creative Commons Attribution 4.0 International (CC BY 4.0)" for the resource "Level II data", ARN `arn:aws:s3:::s3-radaresideam`.

## Shape and conversion

Each natural record is one complete 2.0-degree PPI sweep file: `time` = 1351 rays (one full rotation at 0.266-degree steps) by `range` = 960 gates (125 m, 62.5 m .. 119.9 km).

The pins below are re-checked in download, build and an independent verify walker:

- CDF-1, numrecs 0
- source EDGE, institution EEC, instrument 9100SAN
- fixed_angle 2.0, PPI
- fixed PRT 1/900 s, prt_ratio 1, 0.8 us pulse, 40 samples on every ray, hv_sim polarization
- range lattice, elevations within 1.9–2.1 degrees
- RHOHV and CCORH are `short [time, range]` with `_FillValue` -32768, scale float32(1e-4) and float32(0.01), add_offset 0

The conversion is a big-endian to little-endian byteswap only, in stored ray-major order. There is no unscaling or remap, and the fill is kept.

Sweeps are selected one per 7 days from 2023-12-01 to 2025-09-30. The target hour cycles 00/06/12/18 UTC, falling back to later hours and up to 3 later days. One target (2024-02-16T18) has no data because of an outage.

The exclusion rule drops a sweep from both series if any of these holds: CCORH fill ≥ 80%, RHOHV fill > 1%, fewer than 32 RHOHV codes, fewer than 0.2% of gates with CCORH ≥ 10 dB, or duplicate bytes. It excluded nothing.

## Accepted output

- Pinned sweeps: 95; kept: 95; excluded: 0
- `santa_elena_ppi2deg_rhohv_i16`: 95 samples, 123,211,200 values, 246,422,400 bytes
  - fill 0
  - 59–222 distinct codes per sweep, 223 globally
  - codes 1031–9993
  - aggregate index digest `94805b69ff265779ed71f809022967ffe5c04e7dcdabce6bf762e41d72156b10`
- `santa_elena_ppi2deg_ccorh_i16`: 95 samples, 123,211,200 values, 246,422,400 bytes
  - fill share 1.37–13.37% (mean 7.47%)
  - 105–179 distinct codes per sweep, 214 globally
  - codes 35–8152
  - aggregate index digest `f960adbf31920e2f51e66dec425996ed66f75af3d08549e20e833216079f53b8`
- Total: 190 samples, 246,422,400 values, 492,844,800 bytes; every sample is [1351, 960] int16 LE, 2,593,920 B.
- Strict v2 (driver): STRONG for both series.
  - RHOHV: best_bf 9.67, nearest ArcticDEM maxdate i16 at fdist 0.41 / d_bf 5.06.
  - CCORH: best_bf 3.48, gap -26.2%, nearest CEBSDB SCG i16 at fdist 0.38.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

Minor documentation imprecision: the README and manifest quote probe-time ranges ("65-210 distinct codes", "3-9% fill", "~6800" max). The full build gives 59–222 codes, 1.4–13.4% fill and a maximum of 8152. The numbers above are authoritative.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself and it succeeded (kept=95, excluded=0, byte-for-byte re-derivation, index and manifest agree).
- **build.sh:** reads only `.data/downloads/<id>/`; download.sh is curl-only, with no credentials.
- **Bytes:** I decoded all 190 samples with `struct`.
  - The RHOHV lattice is stable between the earliest and latest 12 sweeps; only 4 extreme codes differ, at about 1e-6 of the mass.
  - The noise-floor modes 3169/3353/3532 hold about 50% of values (top-1 18.9%). There are physical weather gradients in rainy sweeps and a near-range to noise-floor decay along range.
  - The 62% previous-gate equality in RHOHV is processor range smoothing: run starts are uniform mod 4 and even and odd pair equality are equal, so there is no upsampling or duplication.
  - CCORH sits on a 0.3528 dB lattice.
  - Sweep-to-sweep gate equality is 0.08–0.15, so there are no near-duplicates.
  - Azimuth covers one full rotation and elevation is 1.99–2.005 degrees.
- **Homogeneity:**
  - I diffed every non-time metadata variable (transmit power, frequency, gains, PRT, pulse width, n_samples, nyquist, moment attributes) across 2024-07, 2025-05 and 2025-09; all identical.
  - CCORH fill is lower in 2025-03..09 (2–4% against 7–13%), but similar low-fill sweeps occur in 2024 and fill recovers in 2025-09. With unchanged config, unit, scale and lattice, I treat this as within-regime clutter and propagation variability.
- **Width:** the int16 is the archive's stored netCDF `short`, not widened by the recipe. Re-coding it to 8 bits would be a forbidden local remap. CTU-UHB FHR u16 (codes in multiples of 25) and IRIS i16 (unit-DN lattice) are the precedent.
- **Rights:** I fetched the registry YAML myself; CC BY 4.0 covers the exact bucket.
- **Novelty:**
  - `novelty.py --terms` finds no downstream or local recipe with RHOHV or CCORH at 16 bits.
  - `novelty.py --type/--archive` shows only NEXRAD ZDR u16 and FMI PHIDP u16 as same-type families, plus the Munchique SQI u8 in the same archive (0 shared keys).
  - `novelty.py --url` crashes on a tool-side "Invalid IPv6 URL" raised by an existing recipe URL, not by this candidate. I grepped the manifests for `radaresideam` instead: only Munchique matched.
