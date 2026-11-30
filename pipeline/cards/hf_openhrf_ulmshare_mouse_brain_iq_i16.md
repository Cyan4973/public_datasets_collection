# Open-H-RF ULMShare (NVIDIA/Polytechnique Montréal, CC-BY-4.0): In-Vivo Transcranial Mouse-Brain Ultrasound Localization Microscopy Pre-Beamformed Plane-Wave IQ Channel Data (Verasonics Vantage 256, L22-14v), Native Int16 ADC Counts

- Candidate id: `hf_openhrf_ulmshare_mouse_brain_iq_i16`
- Width: int16
- Quantity: Pre-beamformed baseband I/Q channel samples (ADC counts, 14-bit range ±16384) per plane-wave transmit: axial sample x receive element x [I,Q], from contrast-enhanced (microbubble) transcranial ultrasound of anesthetized mice
- Source: https://huggingface.co/datasets/nvidia/Open-H-RF/tree/main/ulmshare
- Resources: https://huggingface.co/datasets/nvidia/Open-H-RF/resolve/main/ulmshare/README.md, https://huggingface.co/api/datasets/nvidia/Open-H-RF/tree/main/ulmshare?recursive=true, https://huggingface.co/datasets/nvidia/Open-H-RF/resolve/main/ulmshare/data/mouse_40_acquisition_1_zea.hdf5
- License: CC-BY-4.0
- License evidence: https://huggingface.co/datasets/nvidia/Open-H-RF/resolve/main/ulmshare/README.md
- License quote: ## License / Terms of Use — Creative Commons Attribution 4.0 International (CC BY 4.0). Retain attribution and identify modifications when reusing the data. (Top-level card: 'license: cc-by-4.0 ... This dataset is ready for commercial or non-commercial uses.')
- Natural record: One plane-wave transmit slab = one HDF5 chunk of tracks/track_0/data/raw_data (n_frames, n_tx, n_ax, n_el, 2): n_ax x n_el x 2 int16 (mouse_40: 2268 x 128 x 2 = 580,608 values, 1.16 MB). Bounded subset: ~10 slabs from a mid-file window of each of ~40 L22-14v acquisitions (one per mouse).
- Estimated samples: 400
- Estimated primary values: 232,000,000
- Estimated download bytes: 330,000,000
- Estimated primary bytes: 465,000,000
- Decode path: curl Range requests on HF resolve URLs (206 confirmed). Header in the first 128 KiB (HDF5 superblock v2; blosc filter 32001 cd_values typesize 2, clevel 7, bitshuffle, zstd). Chunks are stored sequentially from offset 131072, aligned to 128 KiB, so the builder can parse the chunk index or range-fetch a mid-file window and scan 128 KiB-aligned offsets for self-validating blosc1 headers (version 2, flags 0x94, typesize 2, nbytes = n_ax*n_el*4). Decode per block: int32 csize then a zstd frame (zstd CLI, as in the MPC COG recipes), then blosc bit-unshuffle in pure Python via bytes.translate plus big-int OR per bit plane (prototype validated). Result is little-endian int16 [I,Q] interleaved, element-fastest. Read probe/name from the header to keep L22-14v only.
- Novelty kind: new_modality
- Measurement type: ultrasound_rf_channel_data
- Instrument line: verasonics_vantage256_l22_14v_planewave_iq
- Archive collection: huggingface_nvidia_open_h_rf
- Novelty evidence: No ultrasound channel/RF/IQ family exists: vocabulary has only ultrasound_image (B-mode u8, fUS f32). Registry: zenodo_ultrasound_rf_mat_i16 was blocked for lack of a native int16 Verasonics RcvData source, and this is exactly that material. novelty.py --type ultrasound_rf_channel_data: 0 hits; --url: same host (HF) only, no Open-H-RF recipe. Read-only zlsim feature probe on 5 decoded slabs: nearest circor_pcg_pcm_i16 0.0532, vectorview MEG 0.0538, aind 2p movie 0.0584, just outside the 0.05 distance. A sibling RF subset (weillcornell phantom RF) measured 0.047 and 2.9% compression loss vs aind 2p, so it was NOT proposed.
- Homogeneity: One system (Verasonics Vantage 256), one tissue/process (transcranial mouse brain, microbubble contrast, plane-wave ping-pong angles), int16 IQ ADC counts. Restrict to probe L22-14v (77 of 99 acquisitions) so n_el and frequency match; n_ax may vary with imaging depth between acquisitions (record shape is still natural). Do not mix with GEL818iD or L22-14vX acquisitions or other Open-H-RF subsets.
- Risks: Marginal byte-level breadth: feature distance 0.053 to circor PCG on a 5-slab probe from a file start; compression equivalence was not measured. Files are 60-413 GB, so the recipe must be range-bounded (curl -r with retries); the card notes some acquisitions miss channels for the first ~400 transmits, so take a mid-file window. Chunk-index parsing (or aligned-header scanning) adds builder complexity. Bit-unshuffle is pure Python, fine at about 0.5 GB. I and Q are a quarter period apart (Verasonics BS100BW), which is native and documented. Animal data, no PHI.
- Probe evidence: HF API: ulmshare has 103 HDF5 files, 20.74 TB, smallest mouse_40_acquisition_1 59.77 GB. Range GET bytes 0-4194303 -> 206. Header: 'raw_data' at 13168, blosc filter cd (2,2,4,2016?,7,2,5). Blosc1 chunks at 131072, 917504, 1703936... (flags 0x94, nbytes 1,161,216, blocksize 524288, cbytes ~765 KB). Decoded chunk: 580,608 int16, min -16384 max 16384, 16,096 distinct, H0 10.6 bits, mean |v| 461. weillcornell sibling decoded with the same code (RF at 4 samples per carrier period confirmed).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261129_233111_142845.jsonl`).
