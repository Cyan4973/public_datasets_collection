# JWST EDB ACS Fine Steering Mirror ADU command, X axis, float64: development report

## Outcome

`mast_jwst_edb_acs_fsm_adu_command_angle_x_f64` is accepted. It is the second recipe drawn from the JWST Engineering Database (EDB), after `mast_jwst_edb_acs_pointing_quaternion_command_q1_f64`.

Each sample is one whole UTC day of the telemetry mnemonic `SA_ZADUCMDX`. The EDB dictionary describes it as "ADU Commanded FSM Angle (on the sky) - X axis", subsystem ACS, sqlDataType `float`, unit `asec`.

- **What it is:** the Fine Steering Mirror angle that the fine-guidance control law commands to the mirror's Actuator Drive Unit (ADU). The loop closes on FGS guide-star centroids, and this command cancels residual jitter and drift.
- **How it behaves:** a continuously varying loop output at 256 ms, with held stretches.
- **How it differs from q1:** q1 is a piecewise-constant attitude setpoint at about 1.024 s. This is a new quantity from the same source.

Strict v2 rates it STRONG:
- The nearest family is `zenodo_morphodunes_piv_f64:morphodunes_piv_uv_f64` (fdist 0.450, d_bf 0.44, c_top3 0.44), not a clone.
- q1 is at fdist 0.90.
- The best depth-3 ratio is 2.64 (`zl.delta_int`), and the transformer gap is -31.9%.

## Source and rights

- **Source:** the MAST JWST EDB API, `https://mast.stsci.edu/jwst/api/v0.1/Download/file?uri=mast:jwstedb/SA_ZADUCMDX-<YYYYMMDD>T000000-<YYYYMMDD>T235959.csv`. Access is anonymous HTTPS, one whole-day window per request.
- **Pins:** each of the 53 days has its source day, kept rows, CSV bytes and SHA-256 frozen in `days.tsv`, which is byte-identical to the download plan. Any upstream change is fatal in `download.sh`, `build.py` and `verify_check.py`.
- **Downloaded:** 1,153,398,158 CSV bytes, the exact sum of the kept days.
- **License:** MAST Data Use Policy: "Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use."
  - The page restricts only exclusive-access data (which requires authentication), HLSPs and DSS/GSC. EDB telemetry served anonymously is none of these.
  - `download.sh` re-checks the policy sentence and the dictionary record on every run.

## Shape and conversion

- **Natural record:** one UTC day of one mnemonic, 337,497-337,499 rows at 256 ms (86,400 s / 0.256 s = 337,500).
- **Boundary row:** the API prepends one row from the previous day. It is dropped on every day (53/53), and no trailing rows exist.
- **Validation:**
  - the header is exactly `theTime,MJD,euvalue,sqldataType`;
  - every row has type `float`;
  - time is monotone;
  - MJD agrees with theTime to within 2e-8 day;
  - every value is finite.
- **Packing:** `euvalue` is parsed with `float()` and packed `<d` in time order. Nothing is resampled, filled or remapped.
- **Width:** the EDB stores an SQL double, which MAST prints with 10 fixed decimals, so values sit on a 1e-10 decimal lattice (an export artifact). The values are not float32-derived, so float64 is the honest width.
- **Excluded:**
  - the Y-axis twin `SA_ZADUCMDY` (one representative per symmetric pair);
  - the measured FSM position `SO_ZFXPOSNS` (different unit, cadence and lattice);
  - the time and MJD columns;
  - commissioning months.
- **Usability rule (deterministic):** a day must have 320,000-345,000 kept rows, at least 99% of spacings at 256 ms, at least 1,000 distinct values, a mode fraction of at most 0.80, and |v| ≤ 3600 asec. An unusable day is replaced by the next calendar day, up to 10 days later. Realized replacements:
  - 2023-11-01 -> 2023-11-02, because of an 86-minute 64 ms segment (398,107 rows);
  - 2026-11-01 -> 2026-11-03, because the 1st and the 2nd each held a single constant value (safe mode).

## Accepted output

- **Series:** `sa_zaducmdx_fsm_cmd_x_f64` (primary, native_numeric, float64 LE, ieee754)
- **Samples:** 53
- **Primary values:** 17,887,373
- **Primary bytes:** 143,098,984
- **Values per sample:** min 337,497, median 337,498, max 337,499
- **Value range:** -5.0 .. 4.889 arcsec. Per-day standard deviation is 0.037-0.34 and means are near 0.
- **Distinct values per day:** 98,871-334,184
- **Adjacent-repeat fraction:** 0.010-0.707
- **Mode fraction:** up to 0.625, on 2026-11-03, the recovery day after safe mode.

## Judge checks

- **`python3 tools/autocollect/gate.py staging/<id>`:** PASS with no warnings (values 17,887,373; bytes 143,098,984; median 337,498).
- **`bash verify.sh`:** VERIFY OK. The independent csv/Decimal re-derivation, with string-sliced timestamps, equals the sample bytes on all 53 days. Pins, index fields and manifest totals all match. `build.sh` and `build.py` read only local `.data/downloads/<id>/` files.
- **Byte inspection with stdlib `struct`, over all 53 samples:**
  - **Not widened from float32:** no common integer lattice exists (gcd of the 1e10-scaled values is 1). Only about 14% of nonzero values round-trip through float32 at 10 decimals, and those are the small-magnitude values where float32 resolution is finer than 1e-10.
  - **Zeros:** exact zeros are 0.83% of values (loop null).
  - **Clamp:** exactly -5.0 appears on only 344 values over 4 days, with no +5.0. This looks like a command limit, kept as recorded.
  - **Dynamics:** excerpts are smooth loop-driven sequences, with a median nonzero step of 2.6e-4 arcsec.
  - **No near-duplicates:** consecutive days share at most 0.043% of their distinct nonzero values.
  - **Single component:** at least 99.9988% of spacings are at 256 ms on every day, with no interleaved packet stream.
- **Held stretches:** the longest constant runs are 211k rows (2026-11-03) and 164k rows (2024-07-01). These are genuine held commands, and every day stays under the pre-declared 80% mode guard. The driver reported no fill warning (first-file mode share 0.069), and the q1 precedent kept dwell days with mode share up to 0.96.
- **Rights:** I read the fetched MAST policy HTML and `dictionary.json` myself (ACS / "ADU Commanded FSM Angle (on the sky) - X axis" / float / asec). A grep of the scripts finds no credentials.
- **Novelty:**
  - `novelty.py --url` crashes on a malformed URL in another recipe, the same tooling bug seen in q1's review. A manual manifest grep finds the EDB host and path only in q1 and this candidate.
  - `--terms` matches only those two recipes, and `--type`, `--instrument` and `--archive` return 0/0/0.
  - The vocabulary holds related but distinct families: CIAO AO WFS slopes (f32), Kepler FGS centroids (f64), Chandra aspect solution (f64) and q1.
  - The label is therefore `new_quantity`, not a new modality.
- **Precedent:** commanded or setpoint signals are already accepted material: q1, `hf_uavsead_px4_actuator_controls_f32` and galvo command recipes.
