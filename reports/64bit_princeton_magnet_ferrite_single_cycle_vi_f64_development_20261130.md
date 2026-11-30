# Princeton MagNet ferrite single-cycle voltage/current float64 development

## Outcome

Accepted `princeton_magnet_ferrite_single_cycle_vi_f64` from the pinned
Princeton MagNet steady-state raw release on Hugging Face.

This is the corpus's first power-magnetics material-characterization family.
Each record is one aligned, filtered excitation cycle of a ferrite toroid on the
MagNet core-loss test bench, under sinusoidal, triangular or trapezoidal
excitation with DC bias and temperature control. Voltage and current are kept as
two separate primary series. Electrical V/I waveforms already exist in the
corpus as 16-bit point-on-wave grid oscillograms (`figshare_oscgrid_comtrade_raw_adc_i16`),
so the novelty kind is `new_source`, not `new_modality`.

## Source and rights

- Source: Hugging Face dataset `minjiechen/MagNet`, release
  `releases/magnet-steady-state-raw` 1.0.0, commit
  `b07e355860adaa8ed7ac91c39a5179817836e9e9`. The repository is public, not
  gated, and its author is `minjiechen` (Princeton Power Electronics Research
  Lab / Minjie Chen).
- Files used:
  - `3E6_TX-22-14-6.4_Data1_Cycle.mat`: 76,127,234 B,
    sha256 `122c97902004149a6e33e4bffc9adb93dd07f2dc11c2a2bb12ffbdbb9d40032f`,
    7,013 records.
  - `N30_22.1X13.7X6.35_Data1_Cycle.mat`: 154,245,838 B,
    sha256 `d2deca26443cc19055a3262d3b3b3a46ee38403acf6911ec29c129307aec0c5a`,
    14,281 records.
- License: CC BY 4.0. The release LICENSE (sha256 `5d4b619e…`, pinned) says:
  "This MagNet dataset release is licensed under the Creative Commons
  Attribution 4.0 International License (CC BY 4.0)." The card metadata says
  `cc-by-4.0`, and `source-catalog.json` says `license.spdx = CC-BY-4.0` with
  `approval_status = approved`.
- Citation: Li et al., IEEE TPEL 2023, doi:10.1109/TPEL.2023.3309232.
- Both files are catalog `provenance_status = verified-pair`. T37 carries an
  owner-attested date exception and is excluded.

## Shape and conversion

- Format: MATLAB v7.3, i.e. a 512-byte userblock followed by HDF5 superblock v0
  with base address 512. Groups are old-style. `/Data/Voltage` and
  `/Data/Current` are IEEE binary64 LE with dims `(1024, N)`, chunked
  `(1024, 7)`, deflate-only.
- Decode: a pure-stdlib reader walks the type-1 chunk B-tree and inflates each
  chunk. It takes column `jj` at stride 7 as measurement `k0+jj`, copying the
  bytes verbatim, and discards the zero-padded edge-chunk columns beyond N.
  Shuffle filters, non-zero filter masks, and wrong dims, dtype or chunk size
  are all fatal.
- Representation: these are the upstream's published "filtered, single-cycle
  derivatives", already stored as double and not instrument-native ADC codes.
  The README discloses this. Nothing is rescaled.
- Value character:
  - Voltage has zero mean to 1e-15 of peak, because the pipeline removed the
    DC offset.
  - Current keeps its DC bias.
  - Each sample has 1023–1024 distinct values.
  - Mantissas are fully used: 0% of voltage values are float32-representable,
    and 2–26% of current values are, scattered across each sample.

## Accepted output

| series | samples | values | bytes |
|---|---|---|---|
| `magnet_cycle_voltage_f64` (V) | 21,294 | 21,805,056 | 174,440,448 |
| `magnet_cycle_current_f64` (A) | 21,294 | 21,805,056 | 174,440,448 |
| total | 42,588 | 43,610,112 | 348,880,896 |

- Each sample is 1024 float64 values (8,192 B). That is one natural measurement
  cycle; samples are not concatenated.
- Drops: 0. 3E6 kept 7,013 of 7,013 and N30 kept 14,281 of 14,281.
- Value ranges from the index:

  | material | voltage | current |
  |---|---|---|
  | 3E6 | −103.70 … 103.60 V | −1.014 … 0.992 A |
  | N30 | −129.69 … 129.30 V | −1.056 … 1.059 A |

- Median absolute peak: 15.2 V and 0.157 A for 3E6; 16.3 V and 0.195 A for N30.
- zlsim breadth: OK. The nearest family is
  `comma2k19_frame_positions_ecef_f64`, at distance 0.0713 (V) and 0.0684 (I),
  with compression loss 0.265 and 0.291.

## Judge checks

- **Gate:** `gate.py` re-run by me: PASS, no warnings.
- **verify.sh:** re-run by me: OK in 28 s. It re-derives all columns, does a
  full byte comparison, and checks sha256, min/max, orphans and manifest counts.
- **Local-only build:** build.sh reads only local files. I grepped
  build.sh, verify.sh and `scripts/` for URLs, curl and credentials and found
  none.
- **Rights:** I read the pinned LICENSE, the release README and
  `source-catalog.json`. An HF API probe at the pinned commit confirmed
  private=False, gated=False and `license:cc-by-4.0`.
- **Bytes**, checked with stdlib struct on 300–400 random samples per series
  and material:
  - Ranges and units are physical.
  - The precision analysis shows no widened float32 lattice.
  - A 1024-point FFT shows broadband harmonics down to a noise floor of
    1e-10 to 1e-12, so there is no few-harmonic reconstruction.
  - Nearest-neighbour maximum difference is at least 0.7% of peak, so there are
    no near-duplicates.
- **Pairing and orientation**, verified physically: cycle-average V·I (core
  loss) is positive for 400 of 400 paired measurements in each material,
  against 69–79% for mismatched pairs. Power factor medians are 0.75 for 3E6
  and 0.33 for N30, which is consistent with high-μ ferrites driven above their
  rated band.
- **Novelty:** `novelty.py` URL/terms and type/instrument/archive queries, plus
  the vocabulary, show no MagNet, ferrite or core-loss family locally, in the
  registry, the ledger or downstream.
