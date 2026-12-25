# PhysioNet CPAP2022 Venturi respiratory airflow float64 development

## Outcome

Accepted `physionet_cpap2022_venturi_respiratory_flow_f64`. It collects the mouthpiece respiratory airflow recorded by the University of Canterbury CPAP2022 bi-directional Venturi device, from the PhysioNet open-access database *Pressure, flow, and dynamic thoraco-abdominal circumferences data for adults breathing under CPAP therapy* (`pressure-flow-circum-cpap` 1.0.0).

This is the first respiratory airflow (pneumotachograph-style flow) family in the corpus at any width. Other respiratory quantities are already covered:
- impedance respiration: `physionet_bidmc_ppg_resp_i16`
- capnograms: `physionet_bcn_sicu_intellivue_capnogram_co2_f32`, `physionet_vet_anesthesia_drager_medibus_capnogram_co2_codes_u16`
- chest-circumference encoder counts: `physionet_peep_reo_cpap_rotary_tape_chest_circumference_counts_u16`, from a different Canterbury PhysioNet project (`respiratory-dataset`)
- ventilator tidal volume: `vitaldb_primus_tidal_volume_ml_u16`

Novelty kind: `new_quantity`.

## Source and rights

- Source: `https://physionet.org/files/pressure-flow-circum-cpap/1.0.0/processed-data/`. The nine `<P>cmH2O_<norm|pant|deep>/` folders hold 269 trial CSVs, 123,209,987 bytes in total.
- Pins:
  - Every CSV is pinned by exact size and by the SHA-256 in the release `SHA256SUMS.txt`, which is itself pinned (96,466 B, `e9606a01…3d207`).
  - `README.txt` and `LICENSE.txt` are pinned as well.
  - `raw-data/` (540 differential-pressure ADC files) and `subject-info.csv` are not fetched.
- License: CC BY 4.0.
  - The release ships the full legal code as `LICENSE.txt` (14,842 B, `9a78e7f2…35fb2`).
  - The landing page, saved at download time, states "Anyone can access the files, as long as they conform to the terms of the specified license" and "Creative Commons Attribution 4.0 International Public License".
  - Access is open, with no data use agreement or credentialing. Only version 1.0.0 exists.
- Citation: Guy, Knopp, Lerios & Chase (2023), doi:10.13026/25q9-y416, plus the standard PhysioNet citation.
- Safety: de-identified healthy volunteers (UC HEC 2020/14/LR). Files are named only by subject number, PEEP and breathing pattern, and the demographics spreadsheet is not downloaded.

## Shape and conversion

- **Natural record:** one processed breathing-trial CSV, i.e. one subject × one PEEP setting (0/4/8 cmH2O) × one breathing pattern (normal about 60 s, panting about 30 s, deep about 60 s), at 100 Hz.
- **Coverage:** all 30 × 9 = 270 combinations except Subject 16 at 4 cmH2O deep, which the publisher does not ship.
- **Header:** every file carries the exact 7-column header `Time [s],Pressure [cmH2O],Flow [L/s],V_tidal [L],Chest [mm],Abd [mm],InspInd`.
- **What is emitted:** the `Flow [L/s]` column, located by header name. Each decimal token, printed with up to 15 significant digits, is parsed to the nearest IEEE-754 double and written little-endian in stored row order.
- **No transformation:** no rounding, resampling, filtering, offset removal or sign normalisation.
- **Signed zeros:** deadband samples printed `-0` are kept as IEEE negative zero, exactly as `float()` returns them.
- **Not emitted:** Pressure (a different quantity), V_tidal (the running integral of Flow), InspInd (indices), Chest/Abd (encoder circumferences, a modality already collected) and raw ADC files.
- **Value structure.** The bytes show that every Flow value is ±k·√n exactly:
  - n is a whole number in [0, 8,741], with 6,131 distinct n used;
  - k = 0.0210541361503678 is a single constant shared by all 269 trials and by both flow directions;
  - this is the Venturi law flow ∝ √ΔP applied to an integer differential-pressure count.
- **Why float64:** the published values are therefore a dictionary of full-mantissa doubles (99 to 2,802 distinct values per trial, median 628). None of the nonzero values is exactly representable as float32, so float64 is the faithful container. Recovering n would be a local remap to a different quantity (differential pressure), not this family.

## Accepted output

- Trials listed and validated: 269
- Trials excluded: 0
- Primary samples: 269 (30 per folder, 29 in `4cmH2O_deep`)
- Primary values: 1,320,692
- Primary bytes: 10,565,536
- Sample sizes:
  - minimum 663 values (Subject 8, 4 cmH2O panting)
  - median 5,509 values
  - maximum 12,091 values
- Per breathing pattern (count / min / median / max values):
  - normal: 90 / 3,415 / 5,850 / 12,091
  - panting: 90 / 663 / 3,281 / 3,347
  - deep: 89 / 2,868 / 5,630 / 6,338
- Flow range: [-1.96842098882407, 1.90315882135237] L/s
- Exact zeros: 282,711 (21.4%), of which 188,022 are negative zero. The per-trial median is 15.9%. A few Subject 30 trials reach 62-89% deadband, and Subject 16 at 8 cmH2O normal breathing is entirely positive. Both are genuine publisher records, kept as is.
- Time-lattice anomalies: 0
- Aggregate SHA-256 of the samples, concatenated in index order: `24ebd2fe906c4e0cf6fb96d11ad512abf50b2c8651ceb26d0f78132d66046daf`
- Strict v2 breadth: STRONG.
  - best_bf 5.24, top operation `zl.tokenize_numeric_sorted`
  - transformer gap -11.34%
  - nearest family `bkg_igs_galileo_broadcast_ephemeris_f64:galileo_inav_cic_rad_f64` at fdist 0.2015 (d_bf 0.13), not a clone
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/physionet_cpap2022_venturi_respiratory_flow_f64` passed with no warnings.
- **Verify:** I ran `bash staging/.../verify.sh` and it passed (269 samples, 1,320,692 values, 10,565,536 bytes, 0 excluded). Verify is an independent re-derivation: it has its own splitter and an exact integer decimal parser, self-tested bit-equal to `float()` on 20,000 tokens. It compares bytes, every index field, stats, stray files, payload uniqueness and manifest totals.
- **Build is offline:** `build.sh` and `cpap_build.py` read only the pinned local CSVs and make no network calls. A grep found no credentials in any script.
- **Square-root law:** with struct, I fit ±k·√n to every one of the 269 samples. Every sample fits with the same k, and in every case n is within 1e-4 of a whole number.
- **Width:** in a 1-in-9 sample subset, 0 of 106,185 nonzero values are exactly representable as float32. Trailing-zero mantissa bits follow a geometric distribution, so the width is not hollow.
- **Near-duplicates:** hashing 50-value windows found no window with non-zero content shared between any two trials.
- **Zero patterns:** I inspected the zero-heavy and all-positive trials in the source CSVs. The `-0` and `0` tokens are literal in the source, and Pressure and V_tidal look normal in those files.
- **Rights:** I read `LICENSE.txt` (CC BY 4.0 legal code) and the saved landing page (open access policy, CC BY 4.0, a single version 1.0.0).
- **Novelty:**
  - `novelty.py --terms venturi pneumotach airflow pressure-flow-circum-cpap spirometr cpap2022 respiratory_flow` matched only this candidate.
  - `--url` crashed inside novelty.py (an IPv6-bracket parse error), so I confirmed by grep that the source path is in no `datasets/` manifest or registry row.
  - `--type respiratory_airflow --instrument canterbury_cpap2022_venturi_pressure_flow_sensor --archive physionet` returned 0 families of the same type or instrument.
  - `--vocabulary` lists no airflow type.
- **Documentation gap:** the builder's notes describe the calibration as "non-linear" with constants "not published". The bytes show it is the single-constant square-root law above. This report records that, and nothing in the recipe needs changing for it.
