# PhysioNet body-sway Bertec centre-of-pressure (AP) float64 development

## Outcome

I accepted `physionet_body_sway_music_vr_bertec_cop_ap_f64` from the immutable PhysioNet release *Body Sway When Standing and Listening to Music Modified to Reinforce Virtual Reality Environment Motion*, version 1.0.0.

It is the first centre-of-pressure (posturography) family in the corpus, at any width. The existing force-plate families carry other quantities:
- `figshare_fukuchi_forceplate_c3d_f32`: C3D force/moment analog channels during walking.
- `mendeley_horst_gait_kistler_forceplate_fz_adc_i16`: Kistler Fz ADC codes.
- `physionet_gaitpdb_ultraflex_insole_vgrf_f64`: in-shoe vertical force during walking at 100 Hz.

None of them contains a CoP trajectory, so the novelty is `new_quantity`.

## Source and rights

- Source: `https://physionet.org/files/body-sway-music-vr/1.0.0/` (doi:10.13026/x32c-cz47).
- Release checksum list: `SHA256SUMS.txt`, 25,985 B, SHA-256 `dfd06bb7ed0eb6bea07c0a2b9ecb060abb9f03268b317ce8062d686f481e2040`. It lists 335 trial CSVs, README.txt, LICENSE.txt and a zero-byte `S19/ECRNOTCOLLECTED.txt` placeholder.
- Trial CSVs: 335 files, 1,208,904,597 B. Each is pinned by exact size and SHA-256 in `scripts/bodysway_pins.py`.
- License: Open Data Commons Attribution License v1.0 (ODC-By-1.0).
  - The release ships the ODC-By text as `LICENSE.txt` (pinned).
  - The project page states "Anyone can access the files, as long as they conform to the terms of the specified license. License: Open Data Commons Attribution License v1.0".
  - Access is anonymous, with no DUA and no credentialing.
  - Attribution is carried in the manifest citation.
- Safety: de-identified recordings (IRB approval and informed consent are stated). Files are named only by subject number and condition, and hold six numeric columns.

## Shape and conversion

Each natural record is one 60-s barefoot quiet-stance trial: one `S<n>/<condition>.csv` with header `Time,Fz,Mx,My,CoPx,CoPy`, CRLF line ends, 6-decimal tokens and a 1 ms Time grid.
- There are 28 subjects × 12 sensory conditions: eyes closed / static VR / VR translating anterior-posterior at 0.1 Hz, crossed with Mozart's Jupiter (loudness-modulated at 0.1 Hz or 0.25 Hz, or unmodified) or silence.
- S19 ECR was never collected, which leaves 335 trials.

Each sample is the CoPy column of every row in file order. Each token is parsed to its nearest IEEE-754 double and stored as raw little-endian float64. Nothing is rescaled, offset-shifted, filtered, resampled or de-duplicated.

The 12–24% exact consecutive repeats come from the DAQ holding samples, and they are kept.

CoPy is the Bertec chain's computed CoP output. On every row with Fz ≥ 100 N, CoPy = Mx/Fz within 5.01e-7 m. It is published by the source as-is and labelled `derived_operational_numeric`.

Time, Fz, Mx, My and CoPx are not emitted: CoPx is the medial-lateral sibling of the same output, and the others are different quantities.

Keep rule, applied by both build and verify: a trial is excluded whole if it has fewer than 1,000 rows, if any row has Fz < 100 N, or if its CoPy is constant. The rule removed nothing; the lowest Fz in the release is 481.148456 N.

The only Time step other than 1 ms is the final row of `S18/ECL1.csv` (59.999 → 60.003 s). It is recorded in `ingest_stats.json` and its value is kept.

## Accepted output

- Series: `body_sway_bertec_cop_ap_copy_m_f64` (float64, ieee754, little-endian).
- Trials listed: 335; excluded: 0.
- Primary samples: 335.
- Primary values: 20,040,863.
- Primary bytes: 160,326,904.
- Sample size: minimum 1,471 values (the truncated published trial `S7/WL1`), median 60,000, maximum 60,001.
- CoPy range: −0.147515 m to 0.119221 m. Per-trial span: 6.07 mm to 127.5 mm (median 31.4 mm).
- Distinct values per sample: 852 to 37,045 (median 17,215).
- Repeat-previous share: 0.115 to 0.238 (median 0.201).
- Aggregate SHA-256 over the sample files in sorted order: `fd75b58f0aac027563e3d852ed95a8ea24f29ed42a962b95e38c77b10e8fe9a8`.
- Strict v2 (measured by the driver): OK.
  - Best bruteforce ratio 9.73 (top operation `zl.delta_int`), production gap −3.34%.
  - Nearest family: `appliances_energy_uci:appl_rh_8` at fdist 0.243.
  - No redundant, sibling-clone, fill or interleave flags.

## Judge checks

- `gate.py staging/<id>`: PASS, with no warnings.
- `bash verify.sh`: OK; the independent re-derivation matches all 335 samples byte for byte. `build.sh` reads only the pinned local downloads.
- Raw CSV spot checks: I re-parsed `S21/WR.csv`, the lower-case `S26/ecr.csv` and `S18/ECL1.csv` with `float()`; the packed values equal the sample files exactly.
- Byte inspection with `struct`, on 7 samples and the whole index:
  - 0 values off the 1e-6 lattice.
  - Sway SD 1.9–14.5 mm around subject-specific plate offsets.
  - Successive differences are ADC-quantized (dominant steps ±17–37 µm).
  - Repeat runs have geometric lengths, consistent with DAQ hold and not with upsampling.
  - At most 13 values per sample are f32-exact, so float64 is the honest width.
  - No duplicate prefixes and no shared windows across samples.
- Rights: I read the release LICENSE.txt (ODC-By) and the saved landing page (access policy, ODC-By v1.0, DOI). Grep found no credentials in any script.
- Novelty:
  - `novelty.py --terms` (bertec, centre/center of pressure, posturography, body sway, stabilometry, balance plate) hits only the candidate itself.
  - `--type force_plate_center_of_pressure` and `--instrument bertec_balance_plate` each return 0.
  - `novelty.py --url` crashed on an unrelated corpus URL (urlparse "Invalid IPv6 URL", a tool bug). I replaced it with a grep of `datasets/`, staging manifests and `attempts/` for `body-sway-music`, which found no other recipe.
- Housekeeping: `scripts/__pycache__` from earlier runs is covered by the `__pycache__` rule in `.gitignore`, so it will not be committed.
