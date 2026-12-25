# JWST EDB EPS main bus voltage, average of three readings, float64: development report

## Outcome

`mast_jwst_edb_eps_bus_voltage_avg_f64` is accepted. It is the third recipe drawn from the JWST Engineering Database (EDB), and the first from the Electrical Power Subsystem (EPS). The two earlier EDB recipes, `mast_jwst_edb_acs_pointing_quaternion_command_q1_f64` and `mast_jwst_edb_acs_fsm_adu_command_angle_x_f64`, are both ACS command streams.

Each sample is one whole UTC day of the telemetry mnemonic `SE_ZBUSVLT`. The EDB dictionary describes it as "Bus Voltage (average of 1; 2; 3)": subsystem EPS, tlmIdentifier 29021, sqlDataType `float`, unit `V`.

- **What it is:** the regulated spacecraft main power-bus voltage, about 31.20 V. The onboard value is the mean of three ADC readings.
- **How it behaves:** the averaged reading dithers among a few adjacent levels, each one third of an ADC step apart, at a 1.024 s cadence.
- **Low entropy, but not degenerate:** the stream carries about 1.4-1.8 bits per value. It also has slow load-driven variation and a ~0.2 Hz load ripple that grows over 2022-2026.

Strict v2 rates it OK:
- The nearest family is `noaa_coops_air_pressure_f64` (fdist 0.354, d_bf 0.42, c_top3 1.04), not a clone.
- The best depth-3 ratio is 43.9x (`zl.range_pack`), and the production gap is -0.03%.
- There are no fill, sibling or interleave flags.

## Source and rights

- **Source:** the MAST JWST EDB API, `https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SE_ZBUSVLT-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`. Access is anonymous HTTPS, one whole-day window per request. The endpoint ignores Range, so a failed day is re-fetched whole into a `.part` file with a stall timeout.
- **Pins:** each of the 159 days has its source day, kept rows, CSV bytes and SHA-256 frozen in `days.tsv`, which is byte-identical to the download plan. Any upstream change is fatal in `download.sh`, `build.py` and `verify_check.py`.
- **Downloaded:** 871,748,419 CSV bytes (5,293,593-5,484,038 per day).
- **License:** MAST Data Use Policy: "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use."
  - The page restricts only exclusive-access data (which requires authentication), HLSPs and DSS/GSC. EDB telemetry served anonymously is none of these.
  - `download.sh` re-checks the policy sentence and the dictionary record (EPS / SE_ZBUSVLT / float / V / description) on every run.

## Shape and conversion

- **Natural record:** one UTC day of one mnemonic. That is 84,375-84,378 rows at 1.024 s (86,400 / 1.024 = 84,375), except 2026-08-11, which keeps 81,447 rows after a 25-minute telemetry gap.
- **Boundary row:** the API prepends one row from the previous day, and it is dropped.
- **Validation:**
  - the header is exactly `theTime,MJD,euvalue,sqldataType`;
  - every row has type `float`;
  - time is monotone;
  - MJD agrees with theTime to within 2e-8 day;
  - every value is finite.
- **Packing:** `euvalue` is parsed with `float()` of the 10-decimal text and packed `<d` in time order. Nothing is resampled, filled, remapped or re-quantised.
- **Width:** the EDB stores an SQL double. Every value equals k·0.0024415552707065 V, one third of the ~7.32 mV single-reading ADC step, within the 10-decimal print rounding. The step is non-dyadic, so 0 of 13,412,720 values are float32-exact.
  - The integer code k is a derived re-expression and is not emitted.
  - This follows the accepted lattice-f64 precedents, for example `physionet_cogwear_muse_s_raw_eeg_microvolt_lattice_f64` and `bsebench_tum_vtc5a_checkup_cell_voltage_lattice_f64`.
- **Usability rule (deterministic):** a day must have 50,000-86,000 kept rows, at least 99% of spacings within 1.000-1.048 s, at least 3 distinct values, a mode fraction of at most 0.80, every value within 30-33 V, and every value on the lattice within 6e-11 V. An unusable day is replaced by the next calendar day, up to 10 days later. No replacement was needed.
- **Excluded:**
  - the time and MJD columns;
  - the three individual bus-voltage readings (one representative stream);
  - the other EPS float mnemonics, which are MIRI currents on short decimal lattices that float32 represents exactly.

## Accepted output

- **Series:** `se_zbusvlt_bus_voltage_avg_f64` (primary, native_numeric, float64 LE, ieee754)
- **Samples:** 159, the 1st, 11th and 21st of each month, 2022-08-01 to 2026-12-21, with 0 replaced
- **Primary values:** 13,412,720
- **Primary bytes:** 107,301,760
- **Values per sample:** min 81,447, median 84,375, max 84,378
- **Value range:** 31.1908685833-31.2494659098 V
- **Lattice codes:** 16 in total (k = 12775-12799). Codes 12779-12782 carry 99.5% of values (12780 is 38.9%, 12781 is 49.6%).
- **Distinct levels per day:** 6-10
- **Mode fraction per day:** 0.4296-0.5392
- **Adjacent-repeat fraction per day:** 0.287-0.480
- **float32-exact values:** 0

## Judge checks

- **`python3 tools/autocollect/gate.py staging/<id>`:** PASS with 0 warnings (values 13,412,720; bytes 107,301,760; median 84,375).
- **`bash verify.sh`:** VERIFY OK in 38 s. The independent csv/Decimal re-derivation, with string-sliced timestamps, equals the sample bytes on all 159 days. Pins, index fields and manifest totals all match. `build.sh` and `build.py` read only local `.data/downloads/<id>/` files, and a grep finds no network calls.
- **Byte inspection with stdlib `struct`, over all 159 samples:**
  - **Lattice:** the exact lattice residuals are at most 5.4e-11 V, and 0 values are float32-exact. Each of the 16 levels is a distinct full 64-bit word.
  - **Matches the source:** the raw CSV rows of 2026-12-21 match the stored codes.
  - **No duplicates:** all 159 sample hashes are distinct.
- **Degeneracy:** this was the central question.
  - **Entropy:** H0 is 1.36-1.82 bits per value. H given the previous value is within 0.01 bit of H0, so the stream is near-i.i.d. at lag 1.
  - **Real structure:** 10-minute means vary 2-3x more than i.i.d. noise would. A period-5 ripple grows over the years: mean lag-5 autocorrelation is 0.04 in 2022 and 0.22 in 2026, reaching 0.43 on 2026-12-21, where H given lag 5 is 1.66 against H0 1.82. Its phase drifts within the day, which fits a physical ~0.2 Hz load ripple aliased by the sampling, not an interleave (one mnemonic, one cadence).
  - **Not like the mhkdr thrust rejection:** that recipe claimed a load signal that was mostly missing. Here the claimed quantity, a regulated bus dithering between adjacent levels, is exactly what the bytes hold, and the README says so.
  - **Not like the parkes 2-bit rejection:** that near-i.i.d. 4-symbol stream was rejected only as a Strict v2 clone, and this one is not a clone.
- **Off-nominal row counts:** days with 84,376 rows are a fencepost effect. The 84,377-84,378 days add fewer than ten EDB hour-boundary rows (whole-second timestamps) that hold the previous value. There are no duplicate timestamps, and the cadence fraction is at least 0.99993 on every day. This is immaterial and kept as served.
- **Rights:** I read the fetched MAST policy HTML and `dictionary.json` myself. A grep of the scripts finds no credentials, and the data contains no personal information.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in another recipe, a known tooling bug. A manual manifest grep finds the EDB host and path only in the two ACS recipes and this one.
  - `--terms SE_ZBUSVLT` matches nothing else. "bus voltage" hits only AC-OPF solver outputs and the u8 Q330 supply voltage.
  - `--type` and `--instrument` return 0. `--archive` returns 2 (the ACS siblings, which are not near this family under Strict v2).
  - The label is therefore `new_quantity`.
- **Volume:**
  - 159 of about 1,600 available days, on a deterministic schedule, giving about 107 MB, which matches the downstream ~100 MB per family.
  - The 8x CSV-to-output ratio is tolerable: the API offers only per-mnemonic CSV with timestamps, so no leaner source exists, and the kept natural records are large rather than a thin aggregate.
