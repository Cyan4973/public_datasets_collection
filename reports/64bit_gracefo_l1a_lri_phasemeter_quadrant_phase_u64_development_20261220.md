# GRACE-FO Level-1A LRI phasemeter accumulator uint64 development

## Outcome

Accepted `gracefo_l1a_lri_phasemeter_quadrant_phase_u64`. It comes from the JPL GRACE-FO Level-1A RL04 product `LRI1A` (Laser Ranging Interferometer phase data), as mirrored anonymously by GFZ ISDC.

The family is the raw 64-bit phasemeter accumulator of photodiode quadrant 0 on GRACE C, on days when GRACE C runs the LRI as the cavity-stabilised reference ("master"). It differs from the existing intersatellite-ranging material:
- local `grail_lgrs_kbr1c_ka_band_ranging_f64` and the downstream `kbr1c_*_f64` are processed float64 microwave biased range, range rate and range acceleration;
- this recipe is the native 32.32 fixed-point laser beat-note phase counter, before any ranging processing.

It also differs from the other GRACE-FO recipes, which are different products and quantities:
- `gracefo_l1b_ach1b_transplant_accelerometer_f64`, Level-1B accelerometer;
- `gfz_gracefo_fgm_acal_bnec_f64`, magnetometer.

## Source and rights

- Source: `https://isdc-data.gfz.de/grace-fo/Level-1A/JPL/INSTRUMENT/RL04/<year>/gracefo_1A_<date>_RL04.ascii.LRI.tgz`. This mirrors PO.DAAC `GRACEFO_L1A_ASCII_GRAV_JPL_RL04` (CMR C2036882111-POCLOUD).
- 30 daily tarballs. Name, size, Last-Modified, ETag and sha256 are pinned in `sources.tsv`, 3,201,306,437 bytes in total (102.6-119.2 MB each). The ~400 MB noLRI siblings are never fetched.
- Integrity: download.sh and build.sh enforce the pinned sha256. Every tar member's md5 is checked against JPL's in-tarball `checksum` member.
- License: each kept member header declares `license: https://science.nasa.gov/earth-science/earth-science-data/data-information-policy`, `id: 10.5067/GFJPL-L1A04` and creator NASA/JPL. The CMR collection record carries no UseConstraints and no AccessConstraints. The NASA Earthdata Data Use Guidance designates data from NASA-led missions without a marked restriction as CC0. This is the same basis as the accepted GRACE-FO ACH1B recipe on the same mirror.
- Citation note: CMR's collection DOI is 10.5067/GFL1A-ASJ04; the manifest cites the in-file id.

## Shape and conversion

Each natural record is one `LRI1A_<date>_C_04.txt` member: one UTC day of GRACE C records at ~9.664 Hz (103,476,821-822 ns steps).

Conversion:
- Each value is `(phase0_int << 32) | phase0_frac`. The header documents these as the "Upper 32 bits" and "Lower 32 bits" from quadrant 0 of the photodiode (counts), with coverage_content_type physicalMeasurement.
- Values are written as little-endian uint64 in record order.
- No unwrapping, differencing or flag filtering.
- Column positions come per row from the prod_flag bits and the header variable order. Two prod_flag layouts occur, and phase0 sits at the same position in both.

Not emitted:
- quadrants 1-3, which share the upper word and differ by about 2.8e5 in the lower word, so they are redundant siblings;
- piston_phase, the GRACE D (transponder) member, time tags, SNR/noise and flags.

Role homogeneity is enforced on every day by build and verify:
- only `role: master` records in LHK1A;
- pdh_error_max nonzero in at least 90% of at least 100 reports (observed: 100%);
- the 5-95% spread of the phase0_int increment above 50 counts in every 6,000-step window (observed minimum: 59-430; transponder days are about 1).

The 2022-02-22..2022-09-17 transponder window is excluded from the selection.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 30, 2019-01-01..2022-12-31, evenly spaced over 1,120 eligible days |
| Primary values | 25,027,939 |
| Primary bytes | 200,223,512 |
| Smallest sample | 822,906 values (2021-08-04, file starts ~00:20:48 UTC) |
| Median sample | 834,969 values |
| Largest sample | 834,970 values |
| Gaps, off-lattice steps, rows without phase0 | 0 on every day |
| qualflg | 0 on every row |
| Wraps | 15-16 upper-word drops of exactly 2^31 per day |
| Typical value range | 4.613e18..1.384e19 |
| Restart days | 2021-08-04 spans 6.67e14..1.843e19; 2021-09-19 starts at ~1.49e18 |
| Distinct values | equal to the value count on every day |
| Aggregate SHA-256, samples in date order | `6928739f17fc79c0cb4374d44a0243cc0a9c66f681dbbf56935fbd27023bc1d5` |

Strict v2 verdict is STRONG:
- nearest family `tr_ood:galileo_inav_af0_clock_bias_s_f64`, fdist 0.5086;
- best_bf 2.99 with top op `zl.delta_int`;
- transformer gap_pct -5.01;
- no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself (exit 0, `verify_ok samples=30 bytes=200223512 values=25027939 median_values=834969`).
- **Independent parse:** my own minimal parser (tokens 6 and 7, with prod_flag bits 0-2 asserted set) reproduces two days byte-for-byte:
  - 2019-01-01 (old `0000000111111111` layout);
  - 2021-08-04 (mixed layouts, restart transient).
- **Raw rows:** the first 5 raw rows of 2020-06-15 match the stored hi/lo words exactly. The same rows show quadrants 0-3 sharing the upper word, about 2.8e5 apart in the lower word.
- **Value statistics (struct, 5 days):**
  - first difference 1.5-1.9e14;
  - second difference about ±2-4e9 (orbital Doppler);
  - third difference p1/p99 about ±1.2e6 (noise);
  - byte entropy 8.0 bits in bytes 0 and 3 and about 7.0 bits in byte 7, so the 64-bit width is genuinely used.
- **Restart transient:** on 2021-08-04 the first 3 rows are a relock transient. The accumulator then needs 28,129 rows (3.4% of the day) to reach the band, after which the increments stay in [36,496, 46,072]. It is native and kept as published.
- **Header and rights:** I read the LRI1A header myself (license URL, DOI, the upper/lower 32-bit documentation, qualflg meanings). CMR shows no use or access constraints. The Earthdata guidance page returned CloudFront 403 from this network, so its CC0 quote is taken from the accepted ACH1B precedent.
- **Scripts:** no credentials anywhere. build and verify are local-only. discover.sh is documentation and not on the acceptance path.
- **Novelty:** `novelty.py --terms` finds nothing outside this candidate. `--url` crashes on a corpus-side IPv6-URL parse bug, so I grepped manifests for URL overlap: there is no Level-1A path anywhere. `--type intersatellite_ranging` matches only GRAIL KBR1C (processed f64). There is no instrument_line or archive_collection overlap. Labelled `new_quantity`.
