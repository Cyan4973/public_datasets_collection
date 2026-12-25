# dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64

Whole-cell **current-clamp membrane potential** (volts, 10 kHz, native float64) of
BLA-projecting NBM/SI cholinergic neurons in acute slices from mice and rhesus macaques,
recorded during step-current protocols. Source: DANDI:001261 v0.250917.2023, "BLA-projecting
NBM/SI neurons in mouse and macaque" (Luo, Jiang, Watkins, Talmage, Role, Desai; J. Comp.
Neurol. 532:e70001, 2024). License **CC0-1.0**.

One sample = one `CurrentClampSeries` sweep (`/acquisition/<sweep>/data`, 40,000-100,000
float64 values), copied byte for byte from the NWB file.

## Source and license

- Version metadata `https://api.dandiarchive.org/api/dandisets/001261/versions/0.250917.2023/`:
  `"license": ["spdx:CC0-1.0"]`, access `dandi:OpenAccess`, 152 files, 36 subjects,
  1,554,096,928 bytes. The version is published and immutable.
- Each asset's metadata lists `variableMeasured` = CurrentClampSeries +
  CurrentClampStimulusSeries, with species *Mus musculus* (94 files, 27 mice) or *Macaca mulatta*
  (58 files, 9 macaques).
- Files are fetched anonymously from the public S3 blob URL in each asset's `contentUrl`.

## Regimes and selection (why "> 9 MB")

The dandiset mixes several acquisition representations of the same quantity. An author-time
range probe fetched the first 96 KB of each of the 152 files and classified the first 10,000
values of the first sweep. The probe is `scripts/probe_regimes.py` and its output is
`regime_survey.tsv`. Every file's first data block starts at byte 10,240.

| regime (first sweep) | files | sizes | taken? |
|---|---|---|---|
| **A: level spacing 3.22038e-6 V, 0% float32-exact** | **74** (63 mouse, 11 macaque) | **9.1-27.4 MB** | **yes** |
| 3.2203e-5 V (10x coarser), M#11-Aamir | 2 | 21-23 MB | fetched, excluded by policy |
| float32-exact 2^-15 V (3.05e-5) | 32 | 3.96-5.3 MB | no |
| 0.1/2^15 V (3.0518e-6, not float32-exact) | 33 | 3.96-5.3 MB | no |
| 3.2236e-6 V | 6 | 3.98-5.9 MB | no |
| 3.2211e-6 V (M#11-Aamir) | 3 | 5.25 MB | no |
| 6.1035e-6 V | 2 | 3.98-5.3 MB | no |

Regime A is exactly the set of files larger than 9 MB, minus the two M#11 files. So the pinned,
re-derivable selection rule is **every asset > 9,000,000 bytes, in DANDI path order**: 76 files,
1,197,436,352 bytes (`cells.tsv`). The value policy then keeps a file only if **every**
CurrentClampSeries sweep in it is on regime A, which drops the two M#11 files. Regime A is the
largest regime, the only one shared by both species in large files, and its 74 files hold about
550 MB of primary data. That is under the 1 GB cap, so the whole regime is taken and no
sub-selection is needed.

The level spacing of regime A is not exactly constant. It drifts smoothly and monotonically with
voltage, from 3.22043e-6 V near -80 mV to 3.22032e-6 V near 0 V, so the lattice is not exactly
affine (probably a non-linear calibration in the conversion). For this reason the policy does
not test an affine code lattice. It tests three things instead:

- the nearest gap between distinct levels and the median one-level gap (gaps < 1.5 x nearest)
  both lie in [3.2200e-6, 3.2207e-6] V, which is ±0.01%. The nearest other regimes are 0.02%
  (3.2211e-6) and 0.1% (3.2236e-6) away;
- every gap of up to 64 levels is within 0.01 level of an integer multiple of the median gap
  (observed maximum 0.0013);
- the sweep is quantized (distinct ≤ 50% of N; real sweeps are about 0.5-13%) and float32-exact values
  are ≤ 1% (real: 0%).

## Value policy (identical in build.sh and verify.sh)

Per CurrentClampSeries sweep:

- rate 10,000 Hz and unit `seconds`
- N ≥ 10,000
- all values finite and inside (-0.5, 0.5) V
- ≥ 64 distinct values
- top value ≤ 50%
- the regime-A lattice tests above

A file with any failing sweep, or a layout other than contiguous unfiltered `<f8` with unit
`volts`, conversion 1.0, resolution -1.0 and offset 0.0, is excluded whole and recorded in
`ingest_stats.json`. A sweep byte-identical to an earlier kept sweep is excluded as a copy. In the
realized build, two assets are whole-file duplicates of another asset: all 15 sweeps of CG608
20-Sep-2023 `obj-1ukhfn8` equal `obj-17liqyi`, and all 16 sweeps of M#12-Shahruk 20-Apr-2022
`obj-10wtt0t` equal the space-named M#12-Shahruk 20-Apr-2022 file (31 copy sweeps). At least 70 files and 900
sweeps must survive.

## Conversion

For each kept sweep, the bytes `[address, address + 8N)` of `/acquisition/<sweep>/data` are
written unchanged to
`samples/<id>/current_clamp_vm_f64/<label>__<sweep>.bin`. There is no rescaling: values are in
volts exactly as stored. Index rows carry species, subject, session date, asset id, source path,
sweep name and number, stimulus name, rate, min/max, distinct count, nearest and median gap,
float32-exact count and SHA-256.

Not emitted:

- the CurrentClampStimulusSeries (injected current, under `/stimulus/presentation`)
- amplifier scalars (`bias_current`, `bridge_balance`, ...)
- all files ≤ 9 MB

## Scripts

- `download.sh`: runs the self-test, then re-checks the license, summary and listing against
  `cells.tsv`. It then fetches the 76 whole files (curl `-C -`, stall-bounded, size + DANDI
  sha2-256 checked before rename) and decodes every file (`inventory.json`) as semantic
  validation.
- `build.sh`: runs the self-test and re-checks the metadata from the cached JSON. It then
  re-hashes every file, decodes, applies the policy, and writes samples, `samples.jsonl` and
  `filtered/<id>/ingest_stats.json`.
- `verify.sh`: runs the self-test, then `scripts/verify_cc.py`, an independent re-derivation
  (own walk via full-path `resolve`, `struct.iter_unpack`, own gap and median code,
  `array('f')` float32 test). It byte-compares every sample with its source span, recomputes
  every index field, requires both species to be present, rejects constant or degenerate
  samples, and checks the manifest counts.
- `scripts/cc_selftest.py`: builds a synthetic NWB/HDF5 file byte by byte, using the writer
  helpers of the accepted `dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64`
  self-test. The file has two CurrentClampSeries on a slightly non-affine 3.22e-6 V lattice and
  a decoy TimeSeries. Both decoders must agree, and 8 structural and 13 value-policy
  corruptions must be rejected by both. The corruptions include the float32-exact 2^-15
  lattice, a 10x coarser lattice, the 3.2236e-6 and 0.1/2^15 lattices, unquantized values and
  off-lattice jitter.
- The HDF5 reader `nwb_hdf5.py` is imported, not copied, from
  `datasets/dandi_allen_openscope_npx_running_wheel_encoder_voltage_f64/scripts/`.

## Novelty and neighbours

- Intracellular membrane potential exists locally only at 16 bits
  (`dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16`, ABF int16 codes, gap-free) and
  at 32 bits (`dandi_000020_patchseq_current_clamp_f32`, Allen MIES float32 mV). There is no
  64-bit intracellular family. This is new content in a known modality, at a new width, from a
  new source (different lab, species, cell type and digitizer representation).
- Strict v2 risk: lattice-quantized float64 neighbours such as
  `dandi_000217_findley_mouse_sniff_sensor_voltage_f64` (an exact affine 6.4e-4 V lattice with
  a slow respiration oscillation). Current-clamp sweeps differ in shape: flat plateaus with
  few-level noise, step edges and sparse spike bursts. Whether that keeps the bytes far enough
  apart is unproven until the gate runs.
- `dandi_001752_*` (voltage-clamp postsynaptic currents, if built) is a different quantity
  (amperes, voltage clamp) and must not be merged with this recipe.

## Realized scope

76 files fetched (1,197,436,352 bytes). 2 files excluded by policy (M#11-Aamir 07- and
08-Mar-2022, 3.2203e-5 V lattice, 46 sweeps). 74 files pass; 2 of them are whole-file
duplicates (31 copy sweeps). **72 files contribute 1,291 sweeps** (1,140 mouse, 151 macaque),
69,650,000 float64 values, **557,200,000 bytes**. Sweep lengths: 50,000 values (733 sweeps),
60,000 (387), 40,000 (122), 100,000 (49). Values span -0.1055..+0.0448 V. Realized median
one-level gap per sweep: 3.22033e-6..3.22046e-6 V; nearest gap 3.22032e-6..3.22041e-6 V;
604-9,601 distinct values per sweep.
