# JWST EDB ACS commanded attitude quaternion q1 float64: development report

## Outcome

Accepted `mast_jwst_edb_acs_pointing_quaternion_command_q1_f64`, the first recipe drawn from the JWST Engineering Database (EDB).

Each sample is one whole UTC day of the telemetry mnemonic `SA_ZPTQCMD1`. The EDB dictionary describes it as "Quaternion command input into the pointing control law - q1" (subsystem ACS, sqlDataType `float`). It is the commanded attitude setpoint that JWST's onboard pointing control law tracks:
- piecewise constant during science dwells;
- smooth onboard-generated slew and settle profiles between pointings.

Existing 64-bit attitude quaternion families are different:
- `naif_mro_sc_bus_attitude_ck_f64` holds reconstructed MRO bus attitude from SPICE CK, with interleaved components.
- `naif_msl_m2020_rsm_mast_gimbal_quaternion_f64` holds encoder-derived gimbal q0.

Strict v2 measures this family as STRONG. The nearest family overall is `hf_qualikiz_imas_jet_linear_growth_rate_f64:frequency_norm_0_f64` at fdist 0.546. Best brute-force ratio is 27.6x (top op `zl.delta_int`), and the transformer gap is -40.2%.

## Source and rights

- Source: MAST JWST EDB API, `https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SA_ZPTQCMD1-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`. Access is anonymous HTTPS, one whole-day window per request.
- Pins: the source day, kept rows, CSV bytes and SHA-256 of all 176 days are frozen in `days.tsv`. Any upstream regeneration is fatal in `download.sh`, `build.py` and `verify_check.py`.
- Downloaded: 965,260,760 CSV bytes.
- License: MAST Data Use Policy (https://archive.stsci.edu/publishing/data-use): "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use."
  - The restricted subsets the page lists are exclusive-access data, HLSPs (CC BY 4.0) and DSS/GSC (CC BY-NC-SA). EDB telemetry is none of these.
  - `download.sh` re-checks the policy sentence and the dictionary record on each run.

## Shape and conversion

- Natural record: one UTC day of one EDB mnemonic, 81,447-94,923 rows at about 1.024 s.
- Boundary row: the API prepends one row from before the window. It is dropped on every day (176/176), so adjacent days never overlap.
- Validation:
  - the header must be exactly `theTime,MJD,euvalue,sqldataType`;
  - every row must have type `float`;
  - time must not decrease;
  - MJD must agree with theTime to within 2e-8 day;
  - values must be finite.
- Packing: `euvalue` is parsed with `float()` and packed as `<d` in time order. Nothing is resampled or remapped.
- Width: the EDB stores a SQL double, and MAST prints it with 10 fixed decimals. Values therefore sit on a 1e-10 decimal lattice (an export artifact) and none is float32-exact, so float64 is the honest width.
- Excluded:
  - q2-q4, as symmetric siblings with one representative kept;
  - the time and MJD columns;
  - January 2022, because its commissioning cadence was 4.096 s and then 2.048 s.
- Usability rule: a day is unusable with fewer than 80,000 rows, a value outside [-1,1], or fewer than 64 distinct values. An unusable day is replaced by the next calendar day, up to 5 days later. Realized replacements:
  - 2022-07-21 -> 2022-07-22 (constant command);
  - 2026-11-01 -> 2026-11-03 (22 distinct values, then 1).
- Interleaved packets: 10 commissioning days (2022-03-01..2022-06-01) carry an extra interleaved packet stream at about 8.2 s, giving about 95k rows. Those rows are kept as recorded.

## Accepted output

- Series: `sa_zptqcmd1_q1_f64` (primary, native_numeric, float64 LE, ieee754)
- Samples: 176
- Primary values: 14,948,979
- Primary bytes: 119,591,832
- Values per sample: min 81,447, median 84,375, max 94,923
- Value range: -0.874 .. 0.923
- Adjacent-repeat fraction: quartiles 0.73, 0.81 and 0.87 (range 0.49-0.99)
- Distinct values per day: quartiles 10.7k, 15.7k and 22.6k (range 555-39,910)

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings (values 14,948,979; bytes 119,591,832; median 84,375).
- `bash verify.sh`: VERIFY OK. The independent csv/Decimal re-derivation equals the sample bytes on all 176 days; pins, index and manifest totals all match.
- `build.sh` and `build.py` read only local `.data/downloads/<id>/` files.
- Byte inspection with stdlib `struct`, over all samples:
  - 0 of 14.9M values are float32-exact, and the mantissa trailing-zero histogram shows full use.
  - Raw CSV slews are smooth monotone sequences.
  - On the interleaved days, the extra rows lie on the same curve, so the series is single-component.
  - Consecutive days share at most 0.011% of their distinct values, so there are no near-duplicates.
- Fill warning: the driver's 0.8809 is the first file (2022-02-01). Over all days the median mode share is 0.105, and only 3 of 176 days reach 0.8 or more:
  - 2022-02-01: 0.881;
  - 2022-12-01: 0.963;
  - 2023-03-11: 0.868.

  All three are long fixed-attitude dwells whose modes are ordinary quaternion values, not sentinels. The warning is justified by the source.
- Rights: I read the fetched MAST policy HTML and dictionary JSON myself. A grep of the scripts finds no credentials or auth material.
- Novelty:
  - `novelty.py --url` crashes on a bracketed URL in another recipe, so I grepped the manifests by hand: the EDB host and path appear only in this staging recipe.
  - `--terms`, `--type`, `--instrument` and `--archive` give no matches outside this candidate.
  - The vocabulary shows existing f64 spacecraft attitude families (MRO CK, MSL gimbal), so the modality is known and the source is new (`new_source`).
- Precedent: commanded or setpoint signals are already accepted as genuine material (`hf_uavsead_px4_actuator_controls_f32`, `nist_ammt_overhang_x16_xypt_galvo_command_xy_i32`).
