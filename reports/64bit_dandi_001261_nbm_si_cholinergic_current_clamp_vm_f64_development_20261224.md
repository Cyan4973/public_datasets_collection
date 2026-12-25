# DANDI:001261 NBM/SI cholinergic current-clamp membrane potential float64 development

## Outcome

Accepted `dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64`, taken from the published, immutable DANDI:001261 version 0.250917.2023: "BLA-projecting NBM/SI neurons in mouse and macaque", Luo, Jiang, Watkins, Talmage, Role and Desai, J. Comp. Neurol. 532:e70001, 2024.

This is the first 64-bit intracellular electrophysiology family in the corpus. Membrane potential already exists locally in two other forms:
- 16 bits: `dandi_002181_inferior_olive_gapfree_current_clamp_vm_i16`, ABF int16 codes;
- 32 bits: `dandi_000020_patchseq_current_clamp_f32`, Allen MIES float32 mV.

The downstream corpus has no intracellular family. This is therefore new content in a known modality, from a new source: different lab, species (mouse and rhesus macaque), cell type, and digitizer representation.

## Source and rights

- Source: DANDI Archive dandiset 001261, version 0.250917.2023, DOI 10.48324/dandi.001261/0.250917.2023.
- Assets: 152 NWB icephys files over 36 subjects, 1,554,096,928 bytes.
- License: `"license": ["spdx:CC0-1.0"]` in the version metadata. Access is `dandi:OpenAccess`, both for the dandiset and for every asset.
- Transport: anonymous public S3 blob URLs taken from each asset's `contentUrl`. No credentials are used.
- Data: laboratory-animal acute-slice recordings; no personal data.

## Shape and conversion

The dandiset mixes several acquisition representations of the same quantity. An author-time range probe classified the first sweep of all 152 files (`regime_survey.tsv`):

| regime | files | sizes |
|---|---|---|
| A: 3.22038e-6 V level spacing, 0% float32-exact | 74 (63 mouse, 11 macaque) | > 9 MB |
| 3.2203e-5 V (M#11-Aamir) | 2 | > 9 MB |
| float32-exact 2^-15 V | 32 | ≤ 5.95 MB |
| 0.1/2^15 V | 33 | ≤ 5.95 MB |
| 3.2236e-6 V | 6 | ≤ 5.95 MB |
| 3.2211e-6 V | 3 | ≤ 5.95 MB |
| 6.1e-6 V | 2 | ≤ 5.95 MB |

The pinned selection is every asset larger than 9,000,000 bytes, in DANDI path order: 76 files, 1,197,436,352 bytes, listed in `cells.tsv` with size and DANDI sha2-256.

A per-sweep value policy then keeps a file only if every CurrentClampSeries sweep in it passes:
- rate 10 kHz;
- all values finite, inside ±0.5 V;
- quantized;
- at most 1% float32-exact values;
- nearest gap and median one-level gap both inside [3.2200e-6, 3.2207e-6] V;
- every gap of up to 64 levels near an integer number of levels.

The policy drops the two M#11 files. It also drops 31 byte-identical copy sweeps, which come from two whole-file duplicate assets (CG608 20-Sep-2023 obj-1ukhfn8 and M#12-Shahruk 20-Apr-2022 obj-10wtt0t).

For each kept sweep, the stored bytes `[address, address+8N)` of `/acquisition/<sweep>/data` are copied unchanged. That data is contiguous, unfiltered H5T_IEEE_F64LE with unit `volts`, conversion 1.0, offset 0.0 and resolution -1.0. Not emitted:
- the injected-current CurrentClampStimulusSeries;
- the amplifier scalars;
- the files ≤ 9 MB.

The level spacing drifts smoothly with voltage, so integer re-coding would be a lossy local numericization. Native f64 follows the precedent of the accepted 000217 sniff, OpenScope wheel-encoder and CogWear EEG lattice f64 families.

## Accepted output

- Files fetched: 76 (1,197,436,352 bytes). Excluded by policy: 2. Whole-file duplicates: 2 (31 copy sweeps).
- Contributing files: 72, from 31 subjects.
- Primary samples: 1,291 sweeps (1,140 mouse, 151 macaque).
- Primary values: 69,650,000.
- Primary bytes: 557,200,000.
- Sweep lengths: 40,000 values (122 sweeps), 50,000 (733), 60,000 (387), 100,000 (49). The median is 50,000.
- Value range: -0.10551 to +0.04481 V.
- Distinct levels per sweep: 604 to 9,601 (median 4,395).
- Top-value share: at most 12.5%.
- float32-exact values: 0.
- Strict v2: STRONG.
  - Best compression ratio: 13.17 (`zl.tokenize_numeric_sorted`).
  - Production gap: -28.7%.
  - Nearest neighbour: `noaa_ocs_hydrodata_corpus_christi_mbes_sounding_depth_mllw_f64`, at fdist 0.404 and d_bf 0.42.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `tools/autocollect/gate.py`: PASS, no warnings.
- `bash verify.sh` run by the judge: exit 0. The synthetic self-test (8 structural and 13 value-policy corruptions rejected by both decoders) passed, and the independent re-derivation byte-compared all 1,291 samples with their NWB source spans.
- `build.sh` was confirmed local-only. There are no curl calls or credentials in build.sh, verify.sh or the Python scripts.
- License: fetched the version metadata from the DANDI API. It confirms CC0-1.0, OpenAccess, the pinned name and the assets summary.
- Bytes: `struct`/`array` inspection of 8 samples plus a full pass over all 1,291.
  - No float32-exact values under mV, V or µV scalings.
  - Full mantissas.
  - The spacing drift (3.22042e-6 V below -70 mV to 3.22032e-6 V above -30 mV) confirms a non-affine calibration, not widened codes.
  - Physiological content: baseline median -64.8 mV, ±30 mV step plateaus, spikes in 649 sweeps.
  - 0 duplicate hashes, 0 duplicate prefix or mid-sweep windows. Same subject-date files share at most 0.17% of aligned values.
- Selection: `regime_survey.tsv` agrees exactly with `cells.tsv`. All 74 regime-A files are over 9 MB, and the only non-A files over 9 MB are the two M#11 files.
- Novelty: `novelty.py` URL and term searches, plus the `--type intracellular_ephys` check, found only the local 16-bit and 32-bit families. There were no downstream hits.
