# MSL / Mars 2020 RSM mast gimbal quaternion q0 float64 development

## Outcome

Accepted `naif_msl_m2020_rsm_mast_gimbal_quaternion_f64`. It holds the mast-head pointing of the Curiosity (MSL) and Perseverance (Mars 2020) rovers. The values are the stored scalar quaternion component q0 of the Remote Sensing Mast (RSM) azimuth and elevation gimbal rotations, as archived by NAIF in the `rsm_tlmenc` C-kernels.

The family is distinct from the accepted `naif_mro_sc_bus_attitude_ck_f64`. That recipe uses the same CK type-3 container, but its content is a smoothly rotating orbiter bus attitude. This recipe holds piecewise-constant, single-axis rover actuator angles reconstructed from encoder telemetry. Strict v2 rates all four series STRONG: nearest fdist 0.37-0.42 and production gap -8.5% to -23.4%. The novelty kind is new content in a known modality (CK attitude quaternions).

## Source and rights

- MSL: NASA PDS data set `MSL-M-SPICE-6-V1.0`, volume `MSLSP_1000`, `data/ck/msl_surf_rsm_tlmenc_SSSS_EEEE_vN.bc`. That is 43 sol ranges covering sols 0000-4967, taking the highest version per range (v2 for the seven ranges 0000-0707, v1 elsewhere). The newest file is `4843_4967_v1`, dated 2026-11-24. The SHA-256 pins are trust-on-first-download, because PDS3 publishes no archive checksum.
- M2020: PDS4 bundle `urn:nasa:pds:mars2020_spice`, `spice_kernels/ck/m2020_surf_rsm_tlmenc_SSSS_EEEE_v1.bc`. That is all 17 ranges covering sols 0000-1979. The MD5 is pinned from each PDS4 XML label and the SHA-256 from the realized download.
- Download: 60 whole kernels, 176,613,376 bytes (MSL 150,837,248, M2020 25,776,128), plus the detached labels (SHA-256 pinned).
- Rights: NAIF rules (https://naif.jpl.nasa.gov/naif/rules.html) say: "SPICE kernels placed on the NAIF server may be downloaded and used by anyone"; "Redistribution of SPICE kernels distributed by NAIF is permitted as long as they have not been modified"; "No fees or licensing are required". This is the same basis as `naif_mro_sc_bus_attitude_ck_f64`, `naif_juno_rec_orbit_spk_mda_records_f64` and `nasa_naif_de440s_spk_coefficients_f64`. The material contains no personal data.

## Shape and conversion

The natural record is one archived kernel × one gimbal. Each sample holds all type-3 segments of the gimbal's (instrument, frame) pair, in SCLK order. Those segments abut exactly in SCLK because each kernel is a DAFCAT subset of NAIF's master CK. The (instrument / frame) pairs are:
- MSL azimuth: -76202 / -76201
- MSL elevation: -76204 / -76203
- M2020 azimuth: -168202 / -168201
- M2020 elevation: -168204 / -168203

Word 1 (q0) of each 7-word pointing record is copied bit-exactly to little-endian float64. BIG-IEEE kernels are byte-swapped; there is no arithmetic, no deduplication and no sharding.

Every record is checked to be a pure single-axis rotation: off-axis components are exactly 0.0 and |q|-1 ≤ 1e-9. The excluded remaining vector component is therefore the sin(θ/2) sibling of q0. Also excluded are the angular-velocity words (made up by MSOPCK), the SCLK tags, `rover_tlm` kernels and `tlmres` kernels.

The series are declared `derived_operational_numeric`. NAIF's MSOPCK computed q0 = |cos(θ/2)| from reconstructed encoder Euler angles. The angle itself is not stored, and the quaternion is the pinned operational representation that SPICE consumes.

Seven M2020 kernels (sols 1139-1979) are flagged `sparse_snapshot`. Each holds 270-966 records per gimbal with 16-25 distinct values, near one mast pose. They come from the same script, MSOPCK setup and angle lattice as the dense kernels. They are kept as part of the population and contribute 8,288 values.

## Accepted output

| series | samples | values | bytes | median values |
|---|---|---|---|---|
| `msl_rsm_azimuth_qw_f64` | 43 | 728,513 | 5,828,104 | 17,109 |
| `msl_rsm_elevation_qw_f64` | 43 | 673,993 | 5,391,944 | 15,655 |
| `m2020_rsm_azimuth_qw_f64` | 17 | 118,654 | 949,232 | 9,230 |
| `m2020_rsm_elevation_qw_f64` | 17 | 103,414 | 827,312 | 8,264 |

- Primary samples: 120
- Primary values: 1,624,574
- Primary bytes: 12,996,592
- Median sample: 13,850 values; minimum 270 (sparse M2020); maximum 27,464
- Fill warnings: 0. The largest top-value fraction is 0.29, in the sparse M2020 samples.

## Judge checks

- `gate.py` gave PASS with no warnings. My own run of `verify.sh` gave: verified kernels=60, primary_samples=120, primary_values=1,624,574, fill_warnings=0. It uses an independent struct reader with byte equality for every sample.
- `build.sh` runs `selftest.py` and `build.py`, which import only stdlib modules and use no network. curl appears only in `download.sh` and `discover.sh`/`discover.py`. No credentials appear anywhere.
- Bytes, inspected with struct on about 24 samples:
  - q0 lies in [1.2e-6, 1.0], with repeated pairs at holds and slew ramps between them.
  - repeat-previous is 0.44-0.50 in dense samples; 0 values are float32-exact; zlib gives 2.0-2.8x.
  - Recovered angles are physical (elevation stow about 43°, azimuth stow about 179°).
- Width honesty: θ=2acos(q0) sits on a decimal radian lattice. MSL elevation and M2020 elevation are 100% on 1e-8 rad, M2020 elevation 96% on 1e-5 rad, and azimuth about 35-50% because az>π folds. The README does not mention this. It is NAIF's own stored double with no integer twin in the file and no narrower native width (about 29 bits over 2π exceeds f32). This differs from the TESS COOKED screen-out, where an int16 RAW twin existed with 9-47 levels.
- Duplication:
  - Adjacent kernels overlap by 0.5-0.9% of records, at the archive's one-sol boundary.
  - Adjacent MSL samples share 2-8% of distinct values.
  - verify.sh found no duplicate payloads.
- Sparse M2020 kernels: their comment areas show the same `m2020_rsm_ang2ck.pl` pedigree and MSOPCK setup (EULER ANGLES, DSCLK, DOWN_SAMPLE_TOLERANCE 1e-6, MAXIMUM_VALID_INTERVAL 61) as the dense kernels, and their values sit on the same lattice. I judged them population variation, not a separate regime.
- Rights: I fetched the NAIF rules page myself. The PDS3 label confirms PRODUCER_ID NAIF/JPL and DATA_SET_ID MSL-M-SPICE-6-V1.0.
- Novelty:
  - `novelty.py` crashes on a malformed URL in another recipe. I ran it through a /tmp wrapper that tolerates bad URLs.
  - Only the shared NAIF host-prefix matches came back (MRO, Juno, DE440s, DSK); no term hits in the registry or downstream.
  - The type, instrument and archive queries each returned 0.
  - Strict v2 nearest families are UCI superconductivity and appliances RH, at fdist 0.37-0.42.
