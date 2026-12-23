# physionet_body_sway_music_vr_bertec_cop_ap_f64

Anterior-posterior centre of pressure (CoPy, metres, 1000 Hz) from a Bertec
balance plate, one sample per 60-s quiet-stance trial. Source: PhysioNet
*Body Sway When Standing and Listening to Music Modified to Reinforce Virtual
Reality Environment Motion*, version 1.0.0
(<https://physionet.org/content/body-sway-music-vr/1.0.0/>,
doi:10.13026/x32c-cz47), released under the ODC-By 1.0 license.

## Material

- 28 young adults (aged 18-35) stood barefoot on a Bertec balance plate for 60 s,
  wearing an Oculus Rift headset.
- 12 sensory conditions: eyes closed (`EC*`), a static VR street scene
  (`WO*`), or the scene translating anterior-posterior at 0.1 Hz (`W*`).
  These are crossed with Mozart's Jupiter, loudness-modulated at 0.1 Hz (`L1`)
  or 0.25 Hz (`L2`), unmodified (`R`), or silence (`N`).
- Each trial is one CSV with the header `Time,Fz,Mx,My,CoPx,CoPy`, CRLF line
  ends, and every token printed with exactly 6 decimals. Time is the 1 ms grid
  from 0. The single exception in the release is the last row of
  `S18/ECL1.csv` (row 60,001), which jumps from 59.999000 to 60.003000.
- There are 335 CSVs, because S19 ECR was not collected (the release has a
  zero-byte `S19/ECRNOTCOLLECTED.txt` placeholder). S26's ECR trial is the
  lower-case file `S26/ecr.csv`.
- `S7/WL1.csv` is a truncated trial of 1,471 rows.

## What is emitted

The emitted series is `body_sway_bertec_cop_ap_copy_m_f64`, with one
`S<nn>_<condition>.bin` file per trial. Each file holds the CoPy column of
every row in time order. Each 6-decimal token is parsed to the nearest
IEEE-754 double and stored as raw little-endian float64. Exact repeats are
kept: about 15-22% of consecutive rows repeat the whole tuple, because the DAQ
holds samples.

The other columns are not emitted:

- Time is only the index grid. Build and verify require it to start at
  0.000000, stay on the exact 1 ms lattice and strictly increase. Forward
  steps other than 1 ms are recorded in `ingest_stats.json`
  (`time_steps_not_1ms`) rather than being fatal. The only such step is the
  S18/ECL1 final row above, and its CoPy value is kept.
- CoPx is the medial-lateral sibling of the same derived output. The strict
  sibling-clone rule calls for one representative axis per regime, and AP is
  the axis the study manipulates.
- Fz, Mx and My are different quantities, used here only for validation.

CoPy is labelled `derived_operational_numeric`. Every row satisfies
CoPy = Mx/Fz rounded to 6 decimals (checked to within 1e-6 m), so it is the
plate chain's computed CoP output. It is published as-is in the release, and
the recipe does not compute it.

## Keep rule

Build and verify apply the same rule. A trial is excluded whole if:

- it has fewer than 1,000 rows,
- any row has Fz < 100 N (the subject is partly off the plate, and CoP = M/Fz
  is ill-conditioned there), or
- its CoPy values are constant.

Exclusions, kept short trials, the global minimum Fz and the largest identity
deviation are recorded in `filtered/<id>/ingest_stats.json`. In the realized
build, no trial was excluded: the lowest Fz across all 335 trials is
481.148456 N, and the largest |Mx/Fz - CoPy| is 5.01e-7 m.

The following are fatal: a malformed row, a Time value off the 1 ms lattice or not strictly increasing, a non-finite
value, a wrong header, an identity violation, or a pin mismatch.

## Scripts

- `download.sh`: resumable curl fetch (`-C -`, `--speed-limit`/`--speed-time`,
  no `--max-time`) of:
  - the pinned `SHA256SUMS.txt`, `README.txt` and `LICENSE.txt`,
  - all 335 CSVs, totalling 1,208,904,597 bytes and each pinned by size and
    SHA-256 in `scripts/bodysway_pins.py`,
  - the landing page, kept as license evidence (required phrases are checked).

  It then runs `scripts/bodysway_download_check.py`, which checks the
  SHA256SUMS list, the license and README phrases, and each file's header,
  final CRLF and first row.
- `build.sh` runs `scripts/bodysway_build.py`. It self-tests on synthetic CSV
  text (`scripts/bodysway_synth.py`) before parsing the real files.
- `verify.sh` runs `scripts/bodysway_verify.py`, an independent re-derivation:
  - a full-row regex and an exact integer micro-unit decimal parser,
  - the identity checked in exact integer arithmetic,
  - comparison of sample bytes, index fields, stats, manifest totals, stray
    files and payload uniqueness.

Realized output is 335 samples (median 60,000 values each), about
160 MB.

## Novelty and nearest neighbours

No centre-of-pressure or posturography family exists in the corpus, and
`novelty.py` finds no hits for `bertec`, `center of pressure`,
`posturography` or `body-sway`. The nearest existing families are:

- `physionet_gaitpdb_ultraflex_insole_vgrf_f64`: in-shoe vertical force during
  walking, 100 Hz, 2-decimal newtons, with zero-filled swing phases. It differs
  in quantity, instrument, rate and dynamics.
- The force-plate gait families `figshare_fukuchi_forceplate_c3d_f32` and
  `mendeley_horst_gait_kistler_forceplate_fz_adc_i16` are at other widths.

The queued sister candidate `physionet_micro_standstill_qualisys_head_marker_z_f64`
shares only the "standing still" task. It is a different instrument (optical
mocap) on a different lattice (0.001 mm).

## Citation

Streepey, J., & Dent, S. (2021). Body Sway When Standing and Listening to Music
Modified to Reinforce Virtual Reality Environment Motion (version 1.0.0).
PhysioNet. https://doi.org/10.13026/x32c-cz47. Please also include the standard
PhysioNet citation.

## Realized build

- 335 samples, with 0 excluded.
- 20,040,863 float64 values, 160,326,904 bytes.
- Median 60,000 values per sample. The smallest is `S7/WL1`, with 1,471 values.
- CoPy ranges from -0.147515 m to 0.119221 m.
- Strict v2 (`tools/autocollect/strict_v2.py gate`, run in the build phase)
  returned verdict OK: no redundant series, no sibling clones, no fill or
  interleave warnings. The nearest family is `appliances_energy_uci:appl_rh_8`
  at fdist 0.243 (the clone threshold is 0.15). The nearest with full metrics is
  `bbhf_temperature_mean_f64` (fdist 0.255, d_bf 0.027, c_top3 0.095), which is
  not a clone. `physionet_gaitpdb_ultraflex_insole_vgrf_f64` is not among the
  nearest neighbours. Best bruteforce ratio is 9.73 (top op `zl.delta_int`),
  with a production gap of -3.34%.
