# Spiking Heidelberg Digits (SHD v1.0, Zenke Lab, CC BY 4.0): Per-Utterance Cochlea-Model Spike-Train Firing Times of 10,420 Spoken English/German Digits (700-channel basilar-membrane + hair-cell + bushy-cell model), Native IEEE Float16 Seconds (float_format = ieee754), with Optional UInt16 Cochlear Channel Ids

- Candidate id: `zenkelab_shd_cochlea_spike_times_f16`
- Width: float16
- Quantity: Firing time in seconds of each spike in an utterance's event-based spike train, in non-decreasing time order. Native PyTables VLArray float16 (ieee754). Optional second series from the same records: spikes/units, the tonotopic cochlear channel index 0-699 of each spike (native uint16).
- Source: https://zenkelab.org/datasets/shd/
- Resources: https://zenkelab.org/datasets/shd/shd_train.h5.gz, https://zenkelab.org/datasets/shd/shd_test.h5.gz, https://zenkelab.org/datasets/shd/md5sums.txt, https://zenkelab.org/datasets/shd/README.md
- License: CC BY 4.0
- License evidence: https://zenkelab.org/datasets/shd/README.md
- License quote: The data sets are licensed under the [Creative Commons BY 4.0 license](https://creativecommons.org/licenses/by/4.0/). See the `LICENSE` file in this folder for full details.
- Natural record: One spoken-digit utterance: the variable-length spikes/times[i] vector, one HDF5 VLArray row. Train has 8,156 rows (8,332 per the README) and test 2,088-2,264.
- Estimated samples: 10,420
- Estimated primary values: 85,000,000
- Estimated download bytes: 168,976,888
- Estimated primary bytes: 170,000,000
- Decode path: curl the two .h5.gz files (HEAD: 130,839,480 and 38,137,408 B; md5 in md5sums.txt) and gunzip with Python's gzip module (ISIZE 268,826,085 and 78,719,235 B). Then a pure-stdlib HDF5 reader: superblock v0, then v1 B-tree/SNOD symbol tables to /spikes/times and /spikes/units, then each dataset's chunked vlen layout (16-byte hvl_t refs: length + global-heap collection address + index), then GCOL global-heap objects. Emit raw little-endian float16 bytes unchanged. The repo already has pure-python HDF5 readers to extend: datasets/apple_hypersim_normal_cam_f16/scripts/hypersim_h5.py and datasets/zenodo_calochallenge_showers_f64/scripts/calo_hdf5.py. Validate on the first row: 11,273 spikes, f16 times 0.0, 0.001625, 0.001625, 0.002375, ...
- Novelty kind: new_modality
- Measurement type: neuromorphic_cochlea_spike_events
- Instrument line: lauscher hydrodynamic basilar-membrane + hair-cell + bushy-cell cochlea model (700 channels) applied to Heidelberg Digits recordings
- Archive collection: zenkelab.org/datasets/shd
- Novelty evidence: novelty.py --url https://zenkelab.org/datasets/shd/ gives no URL matches. Terms 'spiking heidelberg' and 'cochlea' have no registry, ledger or downstream hits ('spike times' matches only dandi_000021 Neuropixels f64 at 64 bits). There is no neuromorphic or event-based audio family at any width. The 16-bit IEEE float families are optical flow, normals, EXR, weights, AWQ scales and hidden states. None of them is a monotone non-decreasing f16 timestamp stream with heavy exact repeats (f16 spacing ~0.5 ms near 1 s), so the byte regime should differ from the saturated noisy-float cluster.
- Homogeneity: One coherent process: all utterances come from the same published lauscher cochlea model at the same 700-channel configuration, the same unit (seconds) and the same f16 storage. SSC (Speech Commands through the same model) is deliberately excluded because it would be a sibling clone. Train and test splits share the same generation process. Keep times and units as separate series, never interleaved.
- Risks: (1) The judge may treat model-generated spikes as non-instrumental. Counter-argument: this is the upstream's published, versioned representation, produced from real speech recordings, not a local numericization. (2) The HDF5 vlen/global-heap decoding is new code; if the builder cannot finish it, record needs_tooling. (3) Units u16 (0-699, channel ids) could be called categorical/ID-like. Keep it auxiliary if the judge objects; times f16 alone carries acceptance. (4) Spike-count estimate is from decompressed size (~347 MB total, ~4 B/spike); the realized count may differ by ±20%.
- Probe evidence: Directory listings at zenkelab.org/datasets/shd/ are live, and HEAD on shd_train.h5.gz returns 200. Range GETs of the last 4 bytes give gzip ISIZE: train 268,826,085, test 78,719,235. A 3 MB prefix of shd_test.h5.gz gunzipped to a valid HDF5 (\x89HDF) PyTables file with groups spikes/{times,units}, labels, extra. The first GCOL object holds 22,546 B = 11,273 float16 values, non-decreasing (0.0, 0.001625, 0.001625, 0.002375, 0.002583, ...), which confirms native ieee754 half. The README states CC BY 4.0. Total probe transfer ~3 MB.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_034343_648968.jsonl`).
