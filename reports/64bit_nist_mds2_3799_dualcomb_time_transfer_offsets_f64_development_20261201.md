# NIST mds2-3799 dual-comb optical time-transfer clock-offset float64 development

## Outcome

Accepted `nist_mds2_3799_dualcomb_time_transfer_offsets_f64`. It holds the two complete raw clock-offset records from the NIST Public Data Repository record mds2-3799 v1.0.0, *Data for manuscript entitled "Compact dual comb time-transfer and ranging for future space-based distributed sensing"* (Flood et al., Applied Optics). The data were recorded in September 2023 between two compact (14 L, 10 kg) frequency-comb time-transfer and ranging nodes at NIST Boulder:
- one record over a 1 m fiber reference arm;
- one record over a 4.4 km free-space testbed.

This is not a new modality. Clock-offset series already exist in the corpus as GNSS satellite clock biases (`igs_final_satellite_clock_bias_f64`, nanosecond level, 30 s cadence). This family is a new source: femtosecond-level optical two-way time-transfer residuals at about 1.45 kHz, with a native, slowly coarsening float64 value lattice. zlsim measured it OK, novel against every 64-bit family. The nearest is `globalcmt_mrt_f64`, at distance 0.1134 and loss 0.0409.

## Source and rights

- Record: NIST PDR `ark:/88434/mds2-3799`, version 1.0.0, DOI 10.18434/mds2-3799, accessLevel public, publisher NIST.
- `Fig5.mat`: 635,891,729 B, SHA-256 `7d78d0ab1887d50859b71bded178f5731bd29167db364767734cf34f7eaa25fb`. It is a MAT 5.0 file (PCWIN64, created 2025-04-11) with four miCOMPRESSED double column vectors.
- `README.txt`: 6,993 B, SHA-256 `51b53b241e9dc7a574e9929aca17c6908bc7f060cf3502fa2771cd342d95b599`.
- License: https://www.nist.gov/open/license, declared in the PDR record for the record's components.
  - Works of NIST employees are not subject to US copyright under 17 U.S.C. §105.
  - Where NIST holds rights abroad, it grants a non-exclusive, irrevocable, royalty-free worldwide right to publish, prepare derivative works and distribute.
  - NIST must be acknowledged as the source.
  - The README points to the same NIST copyright, fair-use and licensing statements.
  - Two of the eight authors are non-NIST (University of Colorado, Octosig Consulting), but NIST publishes and licenses the record. This is the same basis as the accepted `nist_ur5_degradation_rtde_tcp_pose_force_f64` and `nist_mds2_4306_apt_oxide_ato_ion_records_f32`.
- `download.sh` re-checks the live record before fetching with resumable curl and verifying size and SHA-256. It checks:
  - the title;
  - version 1.0.0;
  - public access;
  - the license URL;
  - the component sizes and SHA-256.

## Shape and conversion

Each natural record is one complete campaign variable per measurement path. A pure-stdlib MAT v5 reader (`scripts/matv5.py`) stream-inflates the miCOMPRESSED element and validates it:
- header v0x0100 with 'IM';
- the exact top-level element table;
- class double with dims [27151548, 1];
- a miDOUBLE real part and no imaginary part;
- zlib stream termination at the element boundary.

It then copies the 217,212,384 real-part bytes unchanged. Canonical NaNs (`0xfff8000000000000`) mark link fades and stay in place.

Not emitted:
- `*_Elapsed_Time` axes: auxiliary. They run from 0 to 18,754.25 s at a uniform 0.69072 ms.
- `Fig4b.mat:TOF_Difference`: exactly `Clock_offset_4km − Clock_offset_1m − 3.642720e-16 s`, with a residual spread of about 2e-22 s and a NaN set equal to the union of the two. It is a derived view.
- `Fig4a.mat`: optical path length in clock cycles, a different unit, f32-exact on a 2^-16 lattice.
- `Fig6.mat` and `Fig7.mat`: derived PSD and TDEV curves.

**Native quantization.** Both records sit on a shared value grid whose step grows with sample index:
- about 2e-22 s at the start;
- 4.4e-19 s at 1M;
- 1.77e-18 s at 5M;
- 7.07e-18 s from 13M to 20M;
- 1.41e-17 s at 27M.

This is consistent with float64 cancellation against a growing accumulator in the upstream MATLAB chain. It is documented in the manifest and the bytes are not altered. It makes the later parts of each record more compressible than the start.

## Accepted output

- Series: `dualcomb_ottt_clock_offset_f64`, role primary, float64 IEEE-754 little-endian, unit seconds.
- Primary samples: 2.
- Primary values: 54,303,096.
- Primary bytes: 434,424,768.
- Median sample: 27,151,548 values (217,212,384 B).

| sample | source | NaN | NaN runs / longest | zeros | adjacent repeats | distinct in first 1M | min (s) | max (s) | SHA-256 |
|---|---|---|---|---|---|---|---|---|---|
| `clock_offset_1m_fiber_reference.f64` | Fig5.mat:Clock_offset_1m | 45,914 (0.169%) | 657 / 112 | 0 | 8,204 | 320,548 | -4.625076739882529e-14 | 3.2421381882748347e-14 | `231856b3a2b397335fea9eb00addbaea7caa5421b6544db2f187a324e3a898b8` |
| `clock_offset_4p4km_free_space.f64` | Fig5.mat:Clock_offset_4km | 1,627,918 (5.996%) | 333,238 / 454 | 0 | 5,236 | 371,202 | -1.2181936368247846e-13 | 1.9718492621936236e-13 | `7a4e870ba966bc9d90c685b9f0333008a1990b0719b3fd4dcb09630b6387de92` |

Known weaknesses:
- Only 2 natural samples from one 5.2 h session, below the soft guidance of about 5. The release has no further independent raw timing records.
- The coarsening native lattice late in each record.

Housekeeping: an orphan `Fig4b.mat` (290,910,619 B) from an earlier build phase remains in `.data/downloads/<id>/`. The current recipe never fetches or reads it.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.
- `bash staging/<id>/verify.sh`, run by the judge from `/tmp/autocollect/<id>/`: exit 0. It checks the selftest, source SHA, stats recomputed from the files, a fresh-decode SHA match, the exact file and row set, and the manifest totals. `build.sh` and the Python scripts contain no network code; curl appears only in `download.sh`. No credentials are present.
- Independent decode: plain `zlib.decompressobj` plus `struct` tag parsing of Fig5.mat, without the recipe's reader, reproduces both sample SHA-256 values exactly.
- Byte inspection with stdlib `array`/`struct`:
  - Per-decile mean, sd, range and lag-1 autocorrelation: 0.39 to 0.85 on the 1 m path and 0.21 to 0.61 on the 4.4 km path.
  - Exponent histogram: 2^-61 to 2^-44.
  - f32-exact fraction: 0.0.
  - Trailing-zero mantissa histogram: geometric, so the mantissa is full.
  - NaN bit patterns: all canonical.
  - Cross-path correlation is 0.31 to 0.68, and sd(4km−1m) is about each path's own sd. The paths share the slow clock wander but have independent high-frequency noise, so they are not near-duplicates.
  - Per-window grid step and distinct-count measurements confirm the manifest's lattice description.
- TOF_Difference exclusion verified from the local Fig4b.mat: residual −3.642720e-16 s (range 2e-22) over 3.65M checked points, with 0 NaN-set mismatches.
- Rights: the judge read the PDR record JSON, `README.txt`, https://www.nist.gov/open/license, and the NIST copyright/fair-use statements page.
- Novelty:
  - `novelty.py --url https://data.nist.gov/od/ds/mds2-3799/ --terms ...`: no prior use. Clock-offset matches are only the IGS GNSS clock bias, Starlink IRTT RTT, and a screened-out BIPM CGGTTS candidate.
  - `--type/--instrument/--archive`: 0 matches each.
  - `--vocabulary`: the nearest descriptive neighbours are gnss_clock and satellite_laser_ranging_tof.
  - The driver's zlsim measurement is OK.
