# DANDI:000168 loose-seal cell-attached pipette voltage (float64)

**Source.** DANDI:000168, *Simultaneous loose seal cell-attached recordings and
two-photon imaging of GCaMP8 expressing mouse V1 neurons with drifting gratings
visual stimuli* (Rozsa, Liang, Zhang, Hasseman, Kolb, Looger, Svoboda; HHMI
Janelia GENIE project). It is the ground-truth dataset for the jGCaMP8 calcium
indicators: while the two-photon microscope images one layer 2/3 V1 neuron, a
glass pipette in loose-seal (cell-attached, extracellular) contact records its
action potentials.

**License.** CC BY 4.0. The version metadata
(`https://api.dandiarchive.org/api/dandisets/000168/versions/draft/`) declares
`"license": ["spdx:CC-BY-4.0"]` and `dandi:OpenAccess`. download.sh and build.sh
re-check both on every run. Cite the dataset as given in `manifest.toml`.

**Draft-only dandiset.** 000168 has never been published. Its draft was last
modified on 2023-06-20 and its status is `Valid`. Every used asset is pinned in
`recordings.tsv` by asset id, blob id, size, DANDI sha2-256 and etag. Any drift
in those fields stops the run. Every byte range must also return the pinned S3
ETag, so all bytes provably come from the pinned blob. The draft's own modified
date is only logged, so an unrelated metadata edit does not block the run.

## What is collected

- **Series `loose_seal_cell_attached_voltage_f64` (primary).** One sample is the
  whole stored `/acquisition/loose seal recording for movie <M>/data` array of
  one recording.
  - Format: native little-endian IEEE float64, in volts, sampled at 50 kHz.
  - Each recording is 8.1-9.0 M values (about 160-180 s), recorded during one
    two-photon movie.
- **Quantity.** The pipette voltage from a Multiclamp 700B in current-clamp
  mode at gain 0.02. It is a millivolt-scale baseline with slow drift and a
  noise floor a few levels wide, plus sparse extracellular spike waveforms.
- **Lattice.** Values lie on an exact affine digitizer lattice
  `v = v0 + k * 3.2889604e-5 V`. Across 140 probed recording windows the
  maximum deviation was 2.2e-6 steps, and no value was float32-exact.
- **Scope.** 13 recordings from 13 distinct animals: jGCaMP8s 3, jGCaMP8m 3,
  jGCaMP8f 3, jGCaMP7f 2 and XCaMPgf 2. They total 109,722,111 values and
  877,776,888 bytes.
- **Not collected:**
  - VoltageClampSeries recordings. These are the pipette current in amperes on
    a 6.58e-13 A lattice, a different quantity and compression regime.
  - Stimulus series, registered movies (most of the 1.4 TB) and segmentations.

### Selection rule (deterministic, `scripts/probe_selection.py`)

1. Sensor groups are ordered by descending file count: jGCaMP8s (49 files,
   7 animals), jGCaMP8m (47, 7), jGCaMP8f (40, 8), jGCaMP7f (23, 5) and
   XCaMPgf (11, 3).
2. Within a group, animals are taken by ascending ANM number. For each animal,
   take the first cell file that holds any `CurrentClampSeries` loose-seal
   recording, and in that file the CurrentClampSeries with the smallest movie
   index. Cells with only voltage-clamp recordings are skipped: jGCaMP8f
   ANM478342 cell01 and cell03, and jGCaMP7f ANM471991 cell01-03.
3. Each candidate must match the pinned regime: unit `volts`, 50 kHz, gain 0.02
   and the 3.28896e-5 V step. Every probed CurrentClampSeries matched; none
   used another gain or step.
4. Round-robin over the groups, one animal per group per round, until 13
   recordings.

**Cap rationale.** The source has 30 animals and well over 100 CC recordings.
Whole recordings are about 67 MB each and must not be tiled, so 13 of them
(878 MB) is the most that fits with headroom under the 1 GB primary cap.
Taking one recording per animal maximises diversity within that budget.

The probe used the Neurosift LINDI index only to *find* candidates. The recipe
itself never uses LINDI. download.sh re-derives every length and address with
its own HDF5 walk, which matched LINDI for all 13 recordings. It also re-checks
the per-file part of the rule: no earlier movie in the same file may be a
CurrentClampSeries.

## Pipeline

- `download.sh`
  - Runs the self-test.
  - Fetches the version JSON, the dandiset JSON and the asset listing (with
    metadata), then runs `lsr.py check-metadata`.
  - Walks the HDF5 metadata over 8 KiB range blocks (`lsr.py meta-plan`,
    looping until every file resolves). The author probe needed 6 rounds and
    118 blocks (~0.97 MB).
  - Range-fetches each data span exactly: 52 pieces of at most 20 MB,
    877,776,888 bytes in total.
  - Applies the value policy and duplicate check (`lsr.py inventory`).
  - Every curl is resumable at piece granularity and limited by stall
    detection, never by a hard timeout.
- `build.sh` re-runs the self-test, the metadata check and meta-plan from the
  cache (no network). It then writes each recording's bytes unchanged to
  `samples/<id>/loose_seal_cell_attached_voltage_f64/<group>_ANM<animal>_cell<cell>_movie<M>.bin`,
  plus `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh` (`scripts/verify_lsr.py`) checks the output with separate code:
  - It re-walks the HDF5 with its own navigation.
  - It re-applies the value policy with a different method (struct unpacking,
    a median-gap lattice fit, a struct float32 round trip).
  - It byte-compares every sample with its source pieces, rejects duplicates,
    recomputes every index field and checks the manifest's
    `sample_count`/`total_size_bytes`.

**HDF5 layout facts (all 13 files).**

- Superblock v0, with symbol-table groups.
- The data is a contiguous, unfiltered, 1-D H5T_IEEE_F64LE dataset. LINDI shows
  it as 2.5M-value virtual chunks, but it is contiguous on disk.
- `resolution` is NaN, `conversion` is 1.0, and `gain` and `starting_time` are
  scalar f64 datasets (rate attribute 50000.0).
- The reader `scripts/nwb_hdf5.py` is an unchanged-code copy of the accepted
  `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64` reader.

**Value policy.** The same checks run in inventory, build and verify, and every
failure is fatal:

- every value finite, with |v| < 1 V;
- at least 12 distinct values;
- top value at most 50% of samples;
- float32-exact values at most 1%;
- fitted lattice step within [3.28890e-5, 3.28902e-5] V, with every level
  within 0.01 step of the lattice;
- no two recordings byte-identical.

## Novelty and caveats

- **Nearest local families** (all 64-bit DANDI quantized-voltage lattices):
  - `dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64`: whole-cell Vm,
    step 3.22e-6 V, thousands of levels;
  - `dandi_001752_macaque_insula_spontaneous_psc_voltage_clamp_current_f64`;
  - `dandi_000217_findley_mouse_sniff_sensor_voltage_f64`;
  - `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`.
- **How this series differs.** It is an extracellular loose-seal signal: a flat
  noise floor spanning tens of levels, with sparse spikes. Probe windows
  compress far better (zlib 11-15x) than those families typically do.
- **Strict v2 result (build phase, 2026-12-25).** Verdict STRONG, not
  redundant, no fill or interleave warning. Depth-3 best ratio 25.37
  (top op `zl.tokenize_numeric_sorted`), production gap -1.5%. The nearest
  family is `noaa_coops_air_temperature` f64 (fdist 0.47, d_bf 0.048,
  c_top3 0.50, so not a clone); none of the DANDI voltage families above
  appears among the nearest neighbours.
- **Thin per-recording variety.** Whole recordings hold 54-686 distinct
  levels (many recordings use only 15-60 levels in a 50k-value window). This
  is real digitizer output of a quiet extracellular baseline, not a fill
  value. Realized top-value share is at most 0.174, and no value is
  float32-exact.
- **Sample count.** 13 samples is below the ~20 soft guidance. This is a
  consequence of whole ~67 MB natural records under the 1 GB cap, not of a
  thin source.
