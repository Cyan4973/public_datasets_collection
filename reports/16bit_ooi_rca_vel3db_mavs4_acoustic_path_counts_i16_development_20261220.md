# OOI Cabled Array VEL3D-B (Nobska MAVS-4) raw acoustic path counts, int16: development

## Outcome

Accepted `ooi_rca_vel3db_mavs4_acoustic_path_counts_i16` from the OOI raw-data archive.

The recipe emits native 16-bit two's-complement path velocity words from the Nobska MAVS-4 3-D acoustic travel-time current meters (OOI class VEL3D-B) at three units on the seafloor of the OOI Regional Cabled Array:

- VEL3DB101: RS01SLBS-MJ01A, Oregon Slope Base
- VEL3DB301: RS03AXBS-MJ03A, Axial Base
- VEL3DB304: RS03INT2-MJ03D, Axial International District vent field

Before the instrument converts them to cm/s, each word is the differential acoustic travel time along one of the four transducer paths.

This family is distinct from the other accepted `ooi_*` recipes:

- `ooi_ce02shbp_vel3d_adv_amplitude_correlation_u8` is a Nortek Vector Doppler ADV: a different instrument, site, files and quantity.
- `zenodo_adcp_pd0_i16` holds Doppler ADCP earth-frame velocity in mm/s.

Ocean current velocity therefore already exists at 16 bits. This recipe adds a new instrument principle and the raw per-path counts, so it is labelled new content within a known modality.

## Source and rights

- Source: <https://rawdata.oceanobservatories.org/files/>
  - Directories: `RS01SLBS/MJ01A/VEL3DB101/`, `RS03AXBS/MJ03A/VEL3DB301/`, `RS03INT2/MJ03D/VEL3DB304/`
  - Format: one port-agent `.dat` file per UTC day; anonymous HTTPS
- Pinned selection (discover.sh, 2026-12-20): 257 complete-day files, one per unit per 45-day slot from 2015-07-01.
  - Per unit: VEL3DB101 79, VEL3DB301 86, VEL3DB304 92.
  - Size: 2,486,185,856 bytes, each file pinned by size and nginx ETag.
  - Prescreen: 322 candidates tried; 257 pass, 59 fail_paths, 5 fail_records (decimal-cm/s era), 1 fail_windows.
- License: OOI Data Use Policy 1102-00010 v2-00, with User Terms and Conditions 1102-00020 (NSF/OOI attribution).
  - Section 4.1 grants the right "to access, link to and use, create derivative works, publish, distribute, disseminate, transfer, or copy".
  - Section 2 defines OOI data as data "produced by or resulting from instruments connected to the OOI system".
  - Policy PDF sha256: `52dc5db1709f3a264eec678fa8e71a107d3209b83f5ee7999ea1bf11d8b990d2`.

## Shape and conversion

**Decoding.**
- Port-agent frames (sync `a3 9d 7a`, BE length, XOR checksum, NTP timestamp) are walked with resync on errors, and the type-1 payloads are joined and split on CR LF.
- A line is a record only if it fully matches `MM DD YYYY hh mm ss.ss VPA VPB VPC VPD` followed by eight decimal fields.
- Each hex word is converted as `v = int(h,16)`, minus 65536 when v ≥ 32768, and written as little-endian int16.
- Nothing is calibrated, despiked or imputed. Rare corrupt-word excursions (bit-14 flips near ±16–17k, occasional 0x8000) are kept.

**Samples.** One sample is one (unit, complete UTC day) at 1 Hz, in record order.

**Day screen.** A day is kept only if it has:
- at least 82,080 records
- non-conforming lines at most 0.2 % of records
- resync-skipped bytes at most 0.1 % of the file
- first and last port-agent times within 600 s of the day edges
- at least 2 healthy paths

**Per-path health screen.** A path is emitted for a day only if:
- corrupt words (|v| > 4096) are at most 1 %
- it has at least 48 distinct values
- mode share is at most 10 %
- the longest identical run is at most 600
- at least 99 % of words are on the path's residue mod 8

**Path C.** It is decoded and screened but not emitted: Strict v2 clustered it with path D (fdist 0.072, d_bf 0.003). D was kept because it passes the health screen on more days.

## Accepted output

- Days passing the day screen: 255 of 257. VEL3DB304 2023-09-09 and VEL3DB301 2025-04-16 have a garbage first port-agent timestamp.

| series | samples (101 / 301 / 304) | values | bytes |
|---|---|---|---|
| `mavs4_path_a_velocity_counts_i16` | 254 (78 / 85 / 91) | 21,938,903 | 43,877,806 |
| `mavs4_path_b_velocity_counts_i16` | 232 (68 / 77 / 87) | 20,039,259 | 40,078,518 |
| `mavs4_path_d_velocity_counts_i16` | 254 (79 / 85 / 90) | 21,938,903 | 43,877,806 |

- Totals: 740 samples, 63,917,065 values, 127,834,130 bytes.
- Sample size: 85,095–86,397 values, median 86,395.
- Strict v2: verdict STRONG.

  | path | best_bf | gap | nearest fdist (`itslive_l8_pair_vy_i16`) | d_bf |
  |---|---|---|---|---|
  | A | 3.00 | −1.73 % | 0.415 | 0.23 |
  | B | 3.00 | −0.49 % | 0.179 | 0.23 |
  | D | 3.19 | −1.70 % | 0.181 | 0.29 |

  No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py` passes with no warnings.
- **Verify:** `bash verify.sh` was re-run by the judge and passed (`verify_ok days=255 rows=740`). It re-derives every sample independently (its own frame regex, line splitter and struct hex unpack) and checks:
  - bytes, index fields and min/max
  - source SHA-256 against `download_plan.tsv`
  - manifest totals and series directories
- **Local build:** `build.sh` uses local files only; there is no network code in `vel3d.py build` or `verify_vel3d.py`.
- **Bytes:** all 740 samples were read with struct `<h`.
  - Per (path, unit): median per-day standard deviation 213–292 counts, median distinct values 165–239, mode share at most 6.8 %, lattice share at least 99.3 %, corrupt share at most 0.9 %.
  - Hourly means show tidal flow of about ±1,000 counts.
  - No duplicate sample hashes.
  - Same-day cross-path correlations: AB −0.38..0.42, AD −0.45..0.44, BD −0.59..−0.88. The paths are distinct measurements, not copies.
  - About 27 samples are noisy-path days (mostly VEL3DB101 path B in 2017–18, lag-1 autocorrelation 0.2–0.5). They are still on-lattice and carry the tidal signal, so they are native output, not junk.
- **Rights:** the judge fetched the policy PDF and extracted it with stdlib zlib.
  - Its hash matches the manifest, and the section 4.1 grant and section 2 definition were confirmed verbatim.
  - grep found no credentials in any script.
- **Novelty:** `novelty.py --terms` (MAVS, nobska, vel3db, VEL3D-B) matches nothing outside this candidate.
  - The `--url` mode crashes repo-wide on a malformed stored URL, so the judge grepped instead. `rawdata.oceanobservatories.org` appears in 7 accepted `ooi_*` manifests, and none uses the VEL3DB files.
  - `--type` and `--instrument` give 0 matches; `--archive` gives 1 (the ZPLSC u16 backscatter recipe).
- **Cosmetic:** the header comments in `build.sh` and the docstring in `scripts/vel3d.py` still mention four series (A–D). The manifest, README and realized output correctly list A, B and D.
