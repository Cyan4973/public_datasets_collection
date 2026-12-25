# JWST EDB TCS heater-control-loop panel thermistor temperatures, float64: development report

## Outcome

`mast_jwst_edb_tcs_htcl_panel_thermistor_temperature_f64` is accepted. It is the fourth recipe drawn from the JWST Engineering Database (EDB), and the first from the Thermal Control Subsystem (TCS). The three earlier EDB recipes are:
- `mast_jwst_edb_acs_pointing_quaternion_command_q1_f64`: ACS commanded attitude quaternion, piecewise constant.
- `mast_jwst_edb_acs_fsm_adu_command_angle_x_f64`: ACS FSM command angle, jitter.
- `mast_jwst_edb_eps_bus_voltage_avg_f64`: EPS bus voltage, a uniform averaged-ADC lattice dithering over 6-10 codes.

Each sample is one whole UTC day of one heater-control-loop (HTCL) thermistor on a JWST instrument panel:
- **What it is:** the panel temperature in K.
- **How it behaves:** a heater on/off sawtooth with a period of about 10 samples (about 5.5 min). The temperature rises over 2-3 samples and decays over 6-7, with an amplitude of 0.3-1.3 K around a panel setpoint of 280.4-282.3 K.
- **Value lattice:** every value is an entry of one smooth, nonlinear thermistor-calibration lattice.

Strict v2 rates it OK:
- The nearest family is `citibike_2024_trip_geocoords_f64:start_latitude_f64` (fdist 0.160, d_bf 0.67, c_top3 0.67), not a clone.
- The best depth-3 ratio is 15.15x (`zl.tokenize_numeric_sorted`), and the production gap is -6.25%.
- There are no redundant-series, sibling, fill or interleave flags.

## Source and rights

- **Source:** the MAST JWST EDB API, `https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/<MNEMONIC>-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`. Access is anonymous HTTPS, one whole-day window per request.
- **Range:** the endpoint ignores Range, so a failed day is re-fetched whole into a `.part` file with a stall timeout. Requests are serial, with a 1 s pause.
- **Pins:** each of the 1,113 mnemonic-days has its source day, kept rows, CSV bytes and SHA-256 frozen in `days.tsv`. Any upstream change is fatal in `download.sh`, `build.py` and `verify_check.py`.
- **Downloaded:** 193,811,478 CSV bytes (174,113-174,363 per mnemonic-day), with 0 replacements. The December 2022 safe-mode days are included; the heater loops kept running.
- **License:** MAST Data Use Policy: "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use."
  - The page restricts only exclusive-access data (which requires authentication), HLSPs and DSS/GSC. Anonymous EDB telemetry is none of these.
  - `download.sh` re-checks the policy sentence on every run. It also re-checks the seven dictionary records: subsystem TCS, sqlDataType `float`, pinned tlmIdentifiers 61285-61303 and HTCL descriptions.
- **Unit:** the dictionary unit field is `None`. Kelvin is inferred from the values (279.9-282.7 K), and the README says so.

## Shape and conversion

- **Natural record:** one mnemonic over one UTC day. That is 2,636-2,638 rows at 32.768 s, with two exceptions:
  - 2026-08-11 keeps 2,545 rows after a 25-minute telemetry gap;
  - 2026-09-11 keeps 2,640 rows, including three whole-second EDB rows that repeat the previous value. They are served as is, as in the EPS sibling.
- **Boundary rows:** the API adds one row before the window and one after it, and both are dropped by date prefix.
- **Validation:**
  - the header is exactly `theTime,MJD,euvalue,sqldataType`;
  - every row has type `float`;
  - time is monotone;
  - MJD agrees with theTime;
  - every value is finite.
- **Packing:** `euvalue` is parsed with `float()` of the 10-decimal text and packed `<d` in time order. Nothing is resampled, filled, remapped or re-quantised.
- **Width:** the EDB stores an SQL double. The values lie on a non-dyadic, nonlinear calibration lattice, so 0 values are float32-exact. The raw thermistor count is not exposed and is not reconstructed.
- **Usability rule (pre-declared, deterministic):** a day must have all of these:
  - 2,000-2,700 kept rows;
  - at least 99% of spacings within 32.0-33.5 s;
  - at least 8 distinct values;
  - a mode share below 0.80;
  - every value within 270-295 K, with at most 10 decimals;
  - adjacent levels a whole number of steps apart under the cubic step model (tolerance 0.1 step).

  An unusable day would be replaced by the next calendar day, up to 10 days later. None needed it.
- **Excluded as groups, before download:**
  - the 10 B-side redundant twins (symmetric siblings);
  - the 3 passive A panels (ST_ZTC1NRCDA, ST_ZTC1NRSPA, ST_ZTC2NRSPA), which sit on 3-6 levels per day with up to 76% mode share.

## Accepted output

- **Series:** `tcs_htcl_panel_thermistor_temperature_f64` (primary, native_numeric, float64 LE, ieee754)
- **Samples:** 1,113, which is 7 mnemonics x 159 days (the 1st, 11th and 21st of each month, 2022-08-01 to 2026-12-21), with 0 replaced
- **Primary values:** 2,934,113
- **Primary bytes:** 23,472,904
- **Values per sample:** min 2,545, median 2,637, max 2,640
- **Value range:** 279.9365714229-282.7395841816 K
- **Distinct levels over all samples:** 98, forming one contiguous ladder in two setpoint blocks. The step grows from 0.023230 K to 0.023911 K, and the worst lattice residual is 0.0010 step.
- **Mode share per day:** 0.0349-0.1464
- **Per-sample entropy:** H0 3.27-5.53 bits per value, H1 (given the previous value) 2.22-3.13 bits per value
- **float32-exact values:** 0

| mnemonic | levels/day | levels over all days | H0 (bits) | daily mean (K) |
|---|---|---|---|---|
| ST_ZTC1FGSIA | 30-33 | 34 | 4.72-4.76 | 280.698-280.715 |
| ST_ZTC1MIRIA | 37-39 | 40 | 5.12-5.16 | 280.637-280.645 |
| ST_ZTC2FGSIA | 30-31 | 31 | 4.77-4.81 | 280.418-280.424 |
| ST_ZTC2MIRIA | 11-35 | 37 | 3.27-4.98 | 282.007-282.348 |
| ST_ZTC2NRCDA | 51-55 | 57 | 5.43-5.53 | 280.426-280.436 |
| ST_ZTC3FGSIA | 16-19 | 19 | 3.78-3.83 | 280.619-280.645 |
| ST_ZTC3NRCDA | 43-45 | 45 | 5.34-5.38 | 280.819-280.824 |

**Known weakness:** each panel's setpoint and level set are almost fixed over the four years. Day-to-day variety comes from sawtooth phase, amplitude and duty cycle, and no two samples are byte-identical.

## Judge checks

- **`python3 tools/autocollect/gate.py staging/<id>`:** PASS with 0 warnings (values 2,934,113; bytes 23,472,904; samples 1,113; median 2,637).
- **`bash verify.sh`:** VERIFY OK in about 9 s.
  - The independent csv/Decimal re-derivation, with string-sliced timestamps and its own Decimal lattice test, equals the sample bytes on all 1,113 mnemonic-days.
  - Pins, index fields, the lattice of all levels together and the manifest totals all match.
  - `build.sh` and `build.py` read only local `.data/downloads/<id>/` files. A grep finds no network calls; the only URL string fills the index `source_url` field.
- **Byte inspection with stdlib `struct`:**
  - **Spot checks:** 5 samples across panels and years show values of 280.25-282.55 K, a visible heater sawtooth, fully populated low mantissa bits and 0 float32-exact values.
  - **Full pass over all 1,113 samples:** I computed H0 and H1, row counts, how many levels the panels share, and the sorted union of levels. That union is one smooth ladder whose step rises about 5e-6 K per level, plus a single 23-step hole between the ST_ZTC2MIRIA block and the rest.
  - **Raw CSV check:** I read the off-cadence rows of the 2026-09-11 CSV myself: three whole-second rows repeat the previous value. This is immaterial and matches the EPS sibling precedent.
- **Rights:** I read the fetched MAST policy HTML and the seven dictionary JSONs. A grep of the scripts finds no credentials, and the data contains no personal information.
- **Novelty:**
  - `novelty.py --url` crashes on the known malformed-URL bug. A manual manifest grep finds the EDB host only in the three accepted EDB siblings.
  - `--terms ST_ZTC1MIRIA ST_ZTC HTCL thermistor 'panel temperature'` matches only unrelated thermistor families (SIMBA ice i16, mouse sniff voltage, CTD counts).
  - `--type` and `--instrument` return 0, and `--archive` returns the 3 EDB siblings, which are different quantities and not near under Strict v2.
  - The vocabulary has no spacecraft thermal-control type.
  - The label is therefore `new_quantity`.
- **Homogeneity:** one quantity, unit, cadence, calibration lattice and heater-control process. The panels differ only in setpoint and amplitude, which counts as good consolidation of the same quantity across stations. The exclusions were whole groups decided before download.
- **Volume:** 159 days per panel on the sibling day grid. Each panel's stream is nearly stationary, so more days would add near-duplicates in distribution, not diversity. The 8.3x CSV-to-output ratio is tolerable, because the API offers only per-mnemonic timestamped CSV.
