# LRO Mini-RF X-band hybrid-polarity Level-1 CDR float32 development

## Outcome

Accepted `nasa_pds_lro_minirf_xband_l1_polarimetric_f32` after one repair cycle.

The family is lunar hybrid-polarity SAR imagery from the Mini-RF radar on NASA's Lunar Reconnaissance Orbiter. Mini-RF transmits left-circular and receives linear H and V. Each 75 m ground-range pixel holds four values, the Stokes building blocks:
- |H|² (H-receive intensity)
- |V|² (V-receive intensity)
- Re(HV*) (real part of the H/V cross power)
- Im(HV*) (imaginary part of the H/V cross power)

Each band is its own primary series.

The first submission mixed in 2009 COMMISSIONING-phase strips. Those came from the elliptical commissioning orbit, with about 2x the swath width, 14-24% fill, darker intensities and a different Re/H ratio. The repair restricted the family to `MISSION_PHASE_NAME = "NOMINAL MISSION"` and re-selected the strips.

Novelty: the corpus has SAR backscatter only at u8 and u16 (Magellan F-MIDR, Cassini BIDR, Sentinel-1 GRD), and SAR complex SLC as Umbra SICD f32. Nothing has hybrid-polarity cross-power products. Mini-RF does not appear anywhere locally or downstream.

## Source and rights

- Source: NASA PDS Geosciences Node, data set `LRO-L-MRFLRO-4-CDR-V1.0`, volumes `lromrf_0001`, `lromrf_0004` and `lromrf_0005`. Products are `lxb_<orbit>_1cd_xiu_<latlon>_v1.{img,lbl}` (X-band 7140 MHz, `INSTRUMENT_MODE_ID = BASELINE_X`).
- Pinning: 90 image and label pairs in `sources.tsv`, with MD5s from the node's volume MD5 lists (`lromrf_000N_2512xx.md5`) and image sizes equal to LINES×LINE_SAMPLES×16.
- Download: 431,222,178 bytes (430,615,312 image bytes plus about 0.6 MB of labels).
- License: NASA SMD Open Scientific Data Policy (`LicenseRef-NASA-SMD-Open-Data`). The policy says "Mission data are released as soon as possible" and requires SMD-funded information to be "made publicly available". `aareadme.txt` and `errata.txt` state no use restriction. This is the same basis as the accepted same-host `nasa_pds_lro_diviner_edr_detector_counts_u16` and `nasa_pds_lola_rdr_spot_radius_range_i32` recipes.

## Shape and conversion

Selection (`discover.sh` → `sources.tsv`):
- The volume MD5 lists hold 953 `lxb_*_1cd_xiu` strips.
- 312 strips start on or after 2010-12-26 and are dropped. The errata say that from that date the transmitter was off and the data look like noise.
- 53 COMMISSIONING strips and 3 off-nominal geometries (incidence 33.9°, 35.7° and 70.3°) are dropped.
- That leaves 585 eligible strips. 90 are picked at index `floor((2i+1)*585/180)` of the orbit-sorted list.

Each natural record is one strip: a headerless 4-band little-endian PC_REAL raster, sample-interleaved, 16 bytes per pixel. Build splits the bands by taking 4 bytes of every 16 and writes each band unchanged as little-endian float32, shape `[LINES, LINE_SAMPLES]`.

Fill: swath-edge pixels with all four bands exactly 0.0 are native layout (a fill last range column plus a few blank end lines). They are kept in place and recorded per strip as `zero_fill_share`.

Exclusion rule: any non-finite value, or more than 25% fill, excludes a strip. It never fired. A non-nominal mission phase is fatal in download, build and verify.

Values are relative FOCUS processor units, since the X-band data are not absolutely calibrated per the errata. FOCUS 9.0.320 produced 20 strips and 10.0.050 produced 70.

## Accepted output

- Strips pinned and emitted: 90 of 90, none excluded
- Distinct orbits: 90, from 1384 to 6937 (2009-10-15 to 2010-12-25)
- Latitude coverage: 38 strips at the north pole (≥80°N), 33 at northern low and mid latitudes, 19 in the south
- Primary series: 4 (`h_receive_intensity_f32`, `v_receive_intensity_f32`, `cross_power_real_f32`, `cross_power_imag_f32`), 90 samples each
- Primary samples: 360
- Primary values: 107,653,828 (26,913,457 per series)
- Primary bytes: 430,615,312 (107,653,828 per series)
- Sample shape: 1068-6644 lines × 99-117 range samples
- Sample size: minimum 110,004 values, median 262,576, maximum 683,920
- Fill share per strip: 1.14-4.23%, 2.09% pooled
- Value ranges: H 0 to 4.85, V 0 to 1.43, Re -1.17 to 1.28, Im -0.75 to 0.91
- Negative non-fill values: 16.0% of Re, 16.5% of Im

## Judge checks

- **Gate.** `gate.py` gave PASS with no warnings.
- **Verify.** I ran `verify.sh` myself and it passed in 56 s. It decodes each band with an independent regex label parser and struct, compares every band of all 90 strips byte-for-byte, re-applies the exclusion and cross-power rules, and reconciles the manifest totals.
- **Selection.** Re-running `minirf.py select` on the cached discovery labels gave phase_excluded=53, geometry_excluded=3, eligible=585, and the same 90 products as `sources.tsv`. The README's "orbits 1062-6937" eligible span is correct, because orbit 1062 has two products and only the 70.3° one is dropped.
- **Bytes.** I inspected 5 strips across the orbit range:
  - All 256 low-byte mantissa values appear and about 97-98% of values are distinct, so this is native float32 with no widening.
  - |HV*|²/(HV) has a median of 0.14-0.19 and a maximum of 0.92 (below 1), which confirms the band order and the cross-product physics.
  - Lag-1 spatial correlation is about 0.91 along both axes, consistent with multi-looked SAR stored row-major.
  - An independent struct decode of `lxb_06835` matches all four band samples.
  - Prefix MD5s show no duplicate samples.
- **Homogeneity.** Per-strip medians differ less between processor versions than between latitude groups:

  | group | strips | H median | V/H | Re/H |
  |---|---|---|---|---|
  | FOCUS 9.0.320 | 20 | 0.0197 | 0.695 | 0.184 |
  | FOCUS 10.0.050 | 70 | 0.0175 | 0.613 | 0.197 |
  | pole (≥80°N) | 38 | — | 0.678 | — |
  | low latitude | 52 | — | 0.564 | — |

  Instrument, mode, frequency, pixel size, incidence band and units are identical across all strips.
- **Rights.** I read the NASA SMD policy page, `aareadme.txt` and `errata.txt` myself. The errata also confirm the 2010-12-26 transmitter cutoff and that the X-band data are uncalibrated.
- **Novelty.**
  - `novelty.py --url/--terms` found the same host only, with no Mini-RF or hybrid-polarity matches.
  - `--type`, `--instrument` and `--archive` each returned 0.
  - Downstream has no 32-bit SAR; at other widths it has only `magellan_fmidr_sar_backscatter_u8`, `cassini_radar_bidr_sigma0_db_u8` and `sentinel1_grd_hh_dn_u16`.
  - zlsim rates the family OK, with nearest distances of 0.064-0.101.
- **Scripts.** No credentials appear in any script. `build.sh` reads only local files.
- **Doc nit (not blocking).** The header comment of `discover.sh` lists the steps without the mission-phase filter, which `minirf.py select` does apply.
