# DANDI:001261 (Luo et al., J. Comp. Neurol. 532:e70001, 2024; CC0) BLA-Projecting NBM/SI Cholinergic Neurons in Mouse and Macaque: Whole-Cell Current-Clamp Membrane Potential (V) Responses to Step-Current Protocols, Exact Affine ADC Lattice (step about 3.22e-6 V, about 1-6k distinct levels per sweep, float32-exact files excluded), One CurrentClampSeries Sweep per Sample, Bounded Whole-Cell-File Subset, Native Little-Endian Float64

- Candidate id: `dandi_001261_nbm_si_cholinergic_current_clamp_vm_f64`
- Width: float64
- Quantity: Whole-cell current-clamp membrane potential (volts) of basal-forebrain (NBM/SI) cholinergic neurons in acute slices, recorded during step-current protocols. Each sweep holds the resting potential, hyperpolarizing/depolarizing plateaus, and action-potential bursts. Values sit on an exact affine digitizer lattice with step ~3.224e-6 V.
- Source: https://dandiarchive.org/dandiset/001261/0.250917.2023
- Resources: https://api.dandiarchive.org/api/dandisets/001261/versions/0.250917.2023/assets/?page_size=200, https://api.dandiarchive.org/api/assets/6c35e5a1-bbbd-442e-87be-5428005e1c7b/download/
- License: CC0-1.0
- License evidence: https://api.dandiarchive.org/api/dandisets/001261/versions/0.250917.2023/
- License quote: "license": ["spdx:CC0-1.0"]; name 'BLA-projecting NBM/SI neurons in mouse and macaque'; 'These are the physiology data for the paper: Luo et al., "Comparative physiology and morphology of BLA-projecting NBM/SI cholinergic neurons in mouse and macaque", J. Comp. Neurol. 532:e70001 (2024).'
- Natural record: One CurrentClampSeries sweep, acquisition/<sweep>/data (1-D contiguous uncompressed <f8, 20k-50k samples), 13-27 sweeps per cell NWB file. Sample = one sweep; files are kept whole when selecting the bounded subset.
- Estimated samples: 1,200
- Estimated primary values: 70,000,000
- Estimated download bytes: 600,000,000
- Estimated primary bytes: 560,000,000
- Decode path: Pure-stdlib HDF5 contiguous-dataset reader, as for other DANDI NWB recipes. LINDI shows compressor None, so read the data-layout address and size and struct.unpack '<d'. Per-file gate: reject a file if all values are float32-exact (one probed macaque file, step 3.052e-5 = 2^-15, is widened float32), or if it lacks the ~3.22e-6 V affine lattice on >= 99% of values.
- Novelty kind: new_content_same_modality
- Measurement type: intracellular_ephys
- Instrument line: whole_cell_patch_clamp_amplifier_current_clamp_nwb_f64_adc_lattice
- Archive collection: dandiarchive
- Novelty evidence: novelty.py --terms 001261/NBM/SI found nothing; no registry or ledger hit. The measurement type intracellular_ephys exists only at 16 bits (dandi_002181 ABF int16 codes) and 32 bits (dandi_000020 Allen patch-seq f32). There is no 64-bit intracellular-membrane-potential family. Probes over 4 mouse and 3 macaque files: 1,006-5,780 distinct values per 20k-60k, step 3.22e-6 V, lattice_frac 1.00 (0.75 in one), 0% float32-exact, zlib 3.7-5.5x, xz 7.1-9.3x. That is highly compressible structured lattice material, far from the generic noisy-f64 cluster.
- Homogeneity: One quantity (Vm in V), one lab and rig, CurrentClampSeries only (no voltage-clamp series in the probed files). Mouse (sub-CG*, 94 files) and macaque (sub-M2*/M#*/M3*, 58 files) were both recorded on the same 3.22e-6 V lattice. Exclude files that are float32-exact or on the 2^-15 V lattice (seen in 1 of 3 macaque probes): they are a different acquisition representation. A bounded subset is needed because the full dandiset is 1.55 GB of mostly f64 (> 1 GB cap). Select whole cell files in path order (or every other cell across both species) until ~550-600 MB of primary.
- Risks: (1) A minority of files are float32-origin or off-lattice; they need a per-file regime gate, and the realized scope must be documented. (2) Strict v2 neighbours: lattice f64 sensor families (sniff voltage, fNIRS amplitude, cogwear EEG, TUM cell voltage). Spike/step waveform structure and ~5-9x compressibility probably differ, but this is unproven. (3) If dandi_001752 (voltage clamp) is also accepted, the judge may compare the two as siblings, although they are different quantities with different waveform statistics. (4) The NWB unit is 'volts' and values are correctly in V (range -0.08..0.04).
- Probe evidence: DANDI API: published 0.250917.2023, 152 assets, 1,554,096,928 B (asset sizes 3.96-27.4 MB, median 9.1 MB), license spdx:CC0-1.0, species Mus musculus + Macaca mulatta. LINDI: 13-27 CurrentClampSeries per file, data <f8 [40000-50000], compressor None. Ranged GETs (<= 200 KB per sweep) of 7 files gave: sub-CG134 step 3.22e-6 lat 1.00 zlib 5.11; CG398 lat 1.00 zlib 5.48; CG608 lat 1.00; M#19 lat 1.00 zlib 3.74; M22 (a) step 3.224e-6 lat 1.00 f32exact 0.00; M22 (b) step 3.052e-5 f32exact 1.00 (exclude); M31 step 3.22e-6 lat 0.75. The asset download URL answered 206 to a one-byte range GET (-L).

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_64bit/scout.20261224_190811_062811.jsonl`).
