# Tennessee Eastman Process fault-free simulation runs float64 development

## Outcome

Accepted `rieth_tep_faultfree_process_variables_f64`. It holds every fault-free run of the Rieth, Amsel, Tran and Cook (2017) Tennessee Eastman Process (TEP) simulation deposit on Harvard Dataverse.

This is the first chemical-process / industrial-control simulation family in the local corpus. The nearest existing material is real machine-condition telemetry: the UCI hydraulic rig (f32) and MetroPT digital states (u8). Neither has a 64-bit member. Novelty is labelled `new_source`.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/6C3JR1, version 1.0 (released 2017-07-06), *Additional Tennessee Eastman Process Simulation Data for Anomaly Detection Evaluation*.
- Files used:
  - `TEP_FaultFree_Training.RData`: datafile 3031241, 24,678,017 B, MD5 `ec126484534331f85001d8c4ebce6d17`.
  - `TEP_FaultFree_Testing.RData`: datafile 3031240, 47,327,663 B, MD5 `38ad9810fc871026157086ae2c2f0ee9`.
- Files excluded and never fetched: `TEP_Faulty_Training.RData` (494,063,194 B) and `TEP_Faulty_Testing.RData` (836,882,037 B). They hold 20 fault regimes.
- License: the dataset termsOfUse are a public-domain dedication: "dedicated the work to the public domain and has waived his or her rights to the work worldwide under copyright law. You can copy, modify, distribute, and perform the work, for any lawful purpose, without asking permission." The terms also disclaim liability and ask users not to imply endorsement by Pacific Science & Engineering Group.
  - The terms cover the whole deposit, and all four files are unrestricted.
  - `download.sh` re-fetches the metadata each run. It requires version 1.0 RELEASED, the PD sentence, and the pinned ids, names, sizes and MD5s.
- The data is simulated plant data, with no personal content.

## Shape and conversion

Each natural record is one independent simulation run: one distinct `simulationRun` with its own random seed, under normal operation. The plant logs 52 variables every 3 minutes:

- `xmeas_1..41`: feed flows, reactor pressure (kPa), levels, temperatures, compressor work, and analyser mole-% compositions.
- `xmv_1..11`: valve positions and flows.

Each sample is a channel-major little-endian float64 matrix of 52 × N, where `sample[v*N + t]` is variable `v` at step `t`:

- Training series: N = 500 steps (25 h).
- Testing series: N = 960 steps (48 h).

The two splits are separate series so that each series has a single sample shape.

Decoding:

- A pure-stdlib R XDR (RDX2) reader parses the gzip-compressed workspace.
- The recipe groups rows by `simulationRun` and orders them by `sample`.
- Each big-endian R double is byte-reversed to little-endian. Nothing is re-rounded or widened.
- The bookkeeping columns `faultNumber` (all 0), `simulationRun` (exactly 1..500) and `sample` (exactly 1..N per run) are validated but not emitted.

Notes on the values:

- The simulator wrote about 5 significant decimal digits, so values are decimal-derived doubles. This is the native published representation.
- Analyser channels are sample-and-hold, so consecutive values repeat as the physics dictates: xmeas_23..36 hold 50% of steps (6-min analyser) and xmeas_37..41 hold 80% (15-min analyser).

## Accepted output

| series | samples | shape | sample bytes | total bytes |
|---|---|---|---|---|
| `tep_faultfree_training_run_f64` | 500 | 52 × 500 | 208,000 | 104,000,000 |
| `tep_faultfree_testing_run_f64` | 500 | 52 × 960 | 399,360 | 199,680,000 |

- Primary samples: 1,000
- Primary values: 37,960,000
- Primary bytes: 303,680,000
- Median sample: 37,960 values
- Source bytes downloaded: 72,005,680, plus the metadata JSON
- Per-variable distinct counts over a whole file:
  - Lowest: 18 in training and 19 in testing, both `xmeas_9` (reactor temperature, 120.31–120.49 °C).
  - Highest: 45,149 for `xmeas_37` in testing.
  - The `xmv` columns range from 3,175 to 18,760.
  - No variable is constant.
- zlsim breadth: OK. Nearest distances are 0.0876 (training) and 0.0864 (testing), both to decimal-latitude f64 families.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` run by the judge: success in 24.3 s. It checks source MD5s, regroups by sorting (run, sample), re-packs with `struct`, byte-compares all 1,000 samples, and checks SHA-256, index fields, finiteness, non-constancy, and manifest counts and sizes. `build.sh` and `verify.sh` make no network calls.
- Independent decode: my own minimal XDR column walk, which does not use the recipe's `rxdr.py`, matched the samples for runs 1, 77 and 500 and variables xmeas_1, xmeas_9, xmeas_41 and xmv_11, in both files. Source rows are sorted by (run, sample).
- Bytes:
  - IEEE-754 binary64. Every value equals its own 5- or 6-significant-digit decimal rounding.
  - The low mantissa byte has 7.36 bits of entropy, so the width is not hollow.
  - Ranges match TEP physics (reactor pressure ≈2704 kPa, D feed ≈3664 kg/h, A feed ≈0.25 kscmh).
- Duplication:
  - All 1,000 sample SHA-256s are distinct, and the 500 first-step vectors are distinct.
  - No 20-step window of any testing run appears in training.
  - Joint lzma of two runs saves only 2.4% (testing vs testing) and 4.2% (testing vs training) over separate compression, so the runs are independent.
- Rights: I read the termsOfUse in the fetched metadata and re-fetched them live from the Dataverse API. The PD sentence is present, v1.0 is RELEASED, and the file MD5s match.
- Novelty:
  - `novelty.py --url`: only unrelated same-host Dataverse recipes.
  - `--terms` (Tennessee Eastman, TEP, xmeas, xmv, 6C3JR1, Rieth): only this candidate itself plus `tep` substring noise.
  - `--type/--instrument/--archive`: 0/0/0. No downstream match.
- Homogeneity: one simulator, one operating mode, one fixed variable layout and one cadence. The mixed units sit inside a fixed-layout record, as in the accepted `cellpainting_cdrp_cellprofiler_well_profiles_f64`.
- Follow-up (non-blocking): the README says `verify.sh` runs the self-test, but only `build.sh` does. Fix the sentence or add `tep.py selftest` to `verify.sh` in a later cleanup.
