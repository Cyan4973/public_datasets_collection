# Princeton MagNet Ferrite Core Single-Cycle Voltage and Current Waveforms (3E6, N30), Float64

This recipe collects single-cycle **excitation voltage (V) and current (A) waveforms** of
power-magnetics ferrite cores from the Princeton Power Electronics Lab MagNet
steady-state core-loss test bench. Each value is IEEE-754 float64, 1024 points per cycle.
One sample is one measurement's voltage cycle or current cycle. The two
quantities are two separate primary series.

## Source

- Hugging Face dataset `minjiechen/MagNet`, release
  `releases/magnet-steady-state-raw` 1.0.0, pinned to commit
  `b07e355860adaa8ed7ac91c39a5179817836e9e9` (2026-10-12) in every URL.
- The release holds 15 materials. Each has a `Combined.mat` (multi-cycle
  scope sequences plus command metadata) and a `Cycle.mat` (aligned, filtered
  single-cycle voltage/current). This recipe uses **only the Cycle.mat files
  of 3E6 and N30**:

  | material | file | measurements | bytes | sha256 |
  |---|---|---|---|---|
  | 3E6 (Ferroxcube), toroid TX-22-14-6.4 | `3E6_TX-22-14-6.4_Data1_Cycle.mat` | 7,013 | 76,127,234 | `122c9790…40032f` |
  | N30 (TDK/EPCOS), toroid 22.1x13.7x6.35 | `N30_22.1X13.7X6.35_Data1_Cycle.mat` | 14,281 | 154,245,838 | `d2deca26…0c5a` |

  `download.sh` also fetches the release `LICENSE`, `README.md`,
  `source-catalog.json` and `metadata/source_files.jsonl` (all sha256-pinned).
  It checks that both files are listed with these sizes, checksums and record
  counts, with `role=cycle` and `provenance_status=verified-pair`.
- Not used: **T37**, which carries an owner-attested provenance exception
  (embedded processing dates differ between its Combined and Cycle files).
  Also not used: the `Combined.mat` files (a different representation: raw
  multi-cycle scope sequences, 0.3 to 3 GB each), the training-ready Parquet
  release (float32 B/H, a further derivative), and the other 12 materials'
  Cycle files (0.26 to 1.19 GB each). 3E6 and N30 are the two smallest
  verified-pair Cycle files. Taken whole, they already give about 349 MB of
  primary output, well above the roughly 100 MB that downstream selection
  draws per family.

## Rights

`releases/magnet-steady-state-raw/LICENSE`: "This MagNet dataset release is
licensed under the Creative Commons Attribution 4.0 International License (CC
BY 4.0)." The card metadata says `license: cc-by-4.0`, and `source-catalog.json`
says `license.spdx = "CC-BY-4.0"`, `approval_status = "approved"`. Attribution:
the Princeton MagNet dataset; Li et al., "How MagNet: Machine Learning
Framework for Modeling Power Magnetic Material Characteristics", IEEE TPEL
2023, doi:10.1109/TPEL.2023.3309232. Maintainer: Princeton Power Electronics
Research Lab / Minjie Chen.

## What the values are (honest description)

The release card states it plainly: "Cycle files are filtered, single-cycle
derivatives." The Princeton MATLAB pipeline takes oscilloscope captures of the
test bench, then aligns, filters and resamples one excitation period to
1024 points. So these are **pipeline-processed float64 values, not
instrument-native ADC codes**. They are still full-precision doubles. In a
probe chunk, 0 of 7,168 values are float32-representable and 7,168 of 7,168 are
distinct. This is not a widened integer lattice. The excitation is
sinusoidal, triangular or trapezoidal at various frequencies, flux densities,
DC bias levels and temperatures; that is all part of one documented
measurement protocol. Units per the release card: voltage in V, current in A.
The units are confirmed by the Princeton source, not encoded in the MAT files.

## Layout and decode

- MATLAB 7.3 MAT = 512-byte text userblock, then HDF5 superblock v0 with
  base address 512. Every HDF5 address is offset by it. Version-1 object
  headers, old-style groups (symbol table, B-tree type 0, SNOD, local heap).
- `/Data/Voltage` and `/Data/Current`: HDF5 dims `(1024, N)` (MATLAB
  `N x 1024`), IEEE binary64 LE, `MATLAB_class = "double"`, chunked
  `(1024, 7)`, filter pipeline = deflate only (level 3), with a type-1 v1
  chunk B-tree. The recipe fails on shuffle or any other filter, and on any
  chunk whose filter mask is non-zero.
- Each inflated chunk is 7,168 doubles in row-major `[1024][7]`. Column `jj`
  (stride 7) is measurement `k0 + jj`. N is not a multiple of 7: 7013 = 1001·7 + 6
  and 14281 = 2040·7 + 1. The edge chunk is therefore zero-padded, and columns
  ≥ N are discarded.
- Orientation was checked during probing on real chunks. Within-column total
  variation / range is about 2.1–2.6, which is one smooth cycle. Under the
  transposed reading it is 30–280. Build and verify re-check this (median
  must be ≤ 10).
- The parser (`scripts/mat73.py`) is pure stdlib. `scripts/selftest.py`
  builds synthetic MAT-v7.3-like files from scratch: a two-level chunk B-tree,
  a padded edge chunk, and shuffle, non-zero-mask, big-endian and wrong-base
  variants. It checks exact round trip and rejections. build.sh runs it
  first.

## Output

- `samples/<id>/magnet_cycle_voltage_f64/<material>_m<j:05d>.bin`
- `samples/<id>/magnet_cycle_current_f64/<material>_m<j:05d>.bin`
- Each sample is 1024 float64 LE values (8,192 bytes); `j` is the 0-based
  measurement column.
- Index: `index/<id>/samples.jsonl`, with the standard fields plus `material`,
  `source_file`, `source_dataset`, `measurement_index`, `min`, `max`,
  `sha256`. Drop statistics, per-material median absolute peaks and the
  orientation metric are in `filtered/<id>/build_stats.json`.
- Realized scope (build of 2026-11-30): 0 measurements dropped. 3E6 has
  7,013 of 7,013 kept and N30 has 14,281 of 14,281. That gives 21,294
  samples per series, 174,440,448 bytes per series, and 42,588 samples
  totalling 348,880,896 bytes. The median within-column TV/range is 2.29
  for voltage and 2.41 for current, consistent with one smooth cycle.
- Observed value character, from 200 random samples per series:
  - Voltage cycles have zero mean to about 1e-16 relative to peak: the
    pipeline removed the DC offset, which is one sign of the filtering.
  - Current cycles keep their DC-bias offset: mean/peak has a median of
    0.005 and reaches up to 0.82.
  - Samples have 1023–1024 distinct values. No voltage values and about 7%
    of current values are exactly float32-representable.

## Missing values and degeneracy

These arrays have no sentinels. A measurement is dropped from **both**
series, so voltage and current stay paired, if either column contains NaN or
Inf, is all zero, is constant, or is a byte-exact duplicate of an
already-kept column of the same series. The counts are recorded in
`build_stats.json` and in the build/verify logs. verify.sh re-derives every
column independently (explicit per-element offsets) and re-applies the policy.
It byte-compares all samples and checks sha256, min/max and index fields. It
rejects any sample with fewer than 16 distinct values or with one value
covering more than 50% of points, rejects orphan files, and checks the
manifest counts.

## Homogeneity

The data come from one test bench and one processing pipeline, with one record
shape (one 1024-point cycle) and fixed units per series. Voltage and current
are separate series. The two materials share units and the same
operating-point grid design. Amplitudes vary with the commanded flux density
and frequency within each material. The cross-material scale comparison
(median absolute peak per material and series) is logged by the build.

## Known caveats

- These are processed derivatives, as stated above. The Combined files are
  closer to the scope data but are 2.6 to 4 times larger for these two materials.
- There are many small samples (8 KB each, about 42k files). That is the
  natural record: one cycle per measurement.
- Sinusoidal cycles are smooth periodic curves. Triangular and trapezoidal
  excitation gives piecewise-flat voltage and piecewise-linear current.
