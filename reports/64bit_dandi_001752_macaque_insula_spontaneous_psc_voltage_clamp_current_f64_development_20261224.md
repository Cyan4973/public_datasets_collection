# DANDI:001752 macaque insula PSC voltage-clamp current float64 development

## Outcome

Accepted `dandi_001752_macaque_insula_spontaneous_psc_voltage_clamp_current_f64`
from the published, immutable DANDI:001752 version 0.260825.0222 (Jing & Liu,
"Electrophysiological Dataset of Neuronal Post-Synaptic Currents in the Primate
Anterior Insular Cortex").

This is the first 64-bit voltage-clamp family in the corpus. The only other
voltage-clamp family, `dataverse_yiqibu_voltage_clamp_current_i16` (mirrored
downstream as `voltage_clamp_im_i16`), holds raw ABF int16 ADC codes recorded
from mouse dorsal vagal complex neurons. This recipe holds stored float64
membrane current from macaque cortex, from a different lab, species, export
chain and representation.

Novelty kind: new content in a known modality (`new_content_same_modality`).

## Source and rights

- Source: DANDI Archive dandiset 001752, version 0.260825.0222
  (<https://dandiarchive.org/dandiset/001752/0.260825.0222>).
- Contents: 84 NWB icephys files, 181,662,688 bytes, 5 subjects.
- Pinning: `assets.tsv` pins every asset id, path, size, dandi-etag, sha2-256
  and the API and S3 URLs.
- License: CC-BY-4.0. The version metadata states `license:
  ["spdx:CC-BY-4.0"]` and `access: dandi:OpenAccess`, and each of the 84
  asset records reports `dandi:OpenAccess`.
- Citation, verbatim from the version metadata: Jing, Junzhan; Liu,
  Rui-Feng (2026), DANDI Archive,
  https://doi.org/10.48324/dandi.001752/0.260825.0222
- Safety: the subjects are non-human primates (Macaca fascicularis), so no
  personal data is involved.

## Shape and conversion

Each natural record is one NWB file, which holds one cell recording and
exactly one `VoltageClampSeries`.

- **Sample.** A sample is the whole `/acquisition/VoltageClampSeries/data`
  dataset: a contiguous, unfiltered `H5T_IEEE_F64LE` 1-D array with unit
  `amperes`, conversion 1.0 and offset 0.0.
- **Reader.** The span is located by the accepted standard-library
  `nwb_hdf5.py` reader, which is imported rather than copied, as
  `dandi_000217` does.
- **Copy.** The span is copied byte for byte. Nothing is rescaled, filtered or
  trimmed.
- **Not emitted.** The 3-value command waveform
  (`/stimulus/presentation/VoltageClampStimulusSeries`) is never read.

Every file of the 2020-2021 subjects sits on an exact per-file affine lattice,
`v = min + k × step`, with integer `k` from 0 to 65,533.

- The extreme codes are single samples, so the lattice is a 16-bit
  quantization scaled to each trace's range at export.
- The step varies from 5.23e-16 to 3.32e-14 A between files.
- The step and offset are non-dyadic, so no value is float32-exact. The stored
  float64 is therefore the lossless native form.
- Re-encoding the values as integer codes would be a local numericization.

The 36 Mfa250904 files (2025 sessions of miniature IPSC) are unquantized
floats: 83-100% of their values are distinct and they have no lattice. The
byte-level policy excludes all 36 as a different regime. This is decided on the
bytes, not by subject prefix.

## Accepted output

| | |
|---|---|
| Source files decoded | 84 |
| Kept | 48 |
| Excluded | 36 (all Mfa250904, "not an ADC lattice") |
| Kept per subject | Mfa201023 7, Mfa201030 5, Mfa201126 21, Mfa210403 15 |
| Kept per recording type | sEPSC 18, sIPSC 15, mEPSC 15 |
| Primary values | 12,193,679 |
| Primary bytes | 97,549,432 (float64 LE) |
| Sample size | 95,893 min, 300,000 median, 480,000 max values |
| Value range | -2.138e-9 .. +1.632e-9 A |
| Distinct values per sample | 1,958 - 50,237 |
| Lattice step | 5.227e-16 - 3.317e-14 A, code span 65,533 in every sample |
| Lattice share | 1.0 in every sample |
| float32-exact values | 0 |
| Download | 182,043,683 bytes on disk |
| Strict v2 | OK. Nearest neighbour `noaa_ocs_hydrodata_corpus_christi_mbes_sounding_depth_mllw_f64` (fdist 0.347, d_bf 0.42). Best depth-3 ratio 5.69 (`zl.tokenize_numeric_sorted`), production gap +0.05%. No redundant, sibling, fill or interleave warnings |

## Judge checks

- **Mechanics.** `gate.py` passed with no warnings. I re-ran `verify.sh`
  myself. The self-test passed, and the independent verifier re-derived the
  48/36 split, byte-compared every sample with its HDF5 source span, and
  matched every index field and the manifest counts.
- **Local build.** `build.sh` uses only cached metadata and the downloaded
  files, and re-hashes each file against its pinned sha2-256.
- **Lattice check.** I decoded all 48 samples with stdlib `array('d')` and
  recovered `k = round((v - min) / step)`:
  - maximum lattice error 0.7-2.9e-11 codes;
  - code span 65,533 in all 48 files, with codes 0 and 65,533 each a single
    sample;
  - 0 float32-exact values;
  - all 256 least-significant-byte values present with a near-uniform
    histogram, so the 64-bit width is not hollow.
- **Signal plausibility.** The baseline sign matches the holding potential:
  negative for EPSC at -70 mV, positive for IPSC at +20 mV. Lag-1
  autocorrelation is 0.97-1.00 for codes and 0.17-0.56 for first differences,
  consistent with a filtered current trace. The first sample of several traces
  is a filter start-up transient that is present in the source.
- **Duplicates.** No two samples share a full code sequence or a 5,000-code
  head.
- **Cropped re-saves.** I scanned 8-value signatures quantized at 1 pA across
  all files. Matches were scattered over thousands of offsets, with at most 6-8
  at any single offset, so there are no crops or re-saves.
- **Rights.** I re-probed the version endpoint live: CC-BY-4.0, OpenAccess,
  84 files. No credentials appear in any script.
- **Novelty.** `novelty.py --terms` and `--type/--instrument/--archive` found
  only the 16-bit mouse voltage-clamp family. A manual grep for `001752` found
  only this candidate. `novelty.py --url` crashes on an unrelated malformed
  recipe URL; that is a tool issue, not this recipe's.
- **Homogeneity.** One quantity (A) from one rig and export chain, with an
  identical 65,534-level per-trace lattice process throughout. The 63x
  variation in step comes from per-trace range normalization, not from mixing
  instruments. The EPSC/IPSC baseline sign is the same quantity at different
  command potentials. Splitting by step or by holding potential would be
  arbitrary over-fragmentation.
- **Noted, not blocking.**
  - The NWB rate attribute reads 1000.0. This may not be the true sampling
    rate; it is recorded only and not claimed elsewhere.
  - The builder lowered the minimum length from 100,000 to 60,000 values after
    the first build so that one normal 95,893-value sIPSC recording is kept.
    The selection is a pinned, immutable version, so this cannot drift.
