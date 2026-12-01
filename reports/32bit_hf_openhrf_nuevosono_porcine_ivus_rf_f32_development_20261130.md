# Open-H-RF NuevoSono porcine IVUS raw RF float32 development

## Outcome

Accepted `hf_openhrf_nuevosono_porcine_ivus_rf_f32`. It contains raw pre-envelope intravascular-ultrasound (IVUS) RF frames from the Mosaic Intelligence / NuevoSono in-vivo porcine study, as published in the NVIDIA Open-H-RF zea release.

This family is distinct from the accepted `hf_openhrf_ulmshare_mouse_brain_iq_i16` from the same aggregator, which holds 16-bit baseband IQ channel data from a Verasonics L22-14v linear array. This recipe has a different contributor, source files and instrument: a rotating single-element 30 MHz catheter transducer sampled at 1 GHz as real RF. It is also stored natively as float32. Ultrasound RF channel data already exists locally at 16 bits, so the novelty is labelled `new_content_same_modality` (first ultrasound RF at 32 bits, new instrument line), not `new_modality`. The measured breadth is OK: the nearest family is `downstream:sdd_feat` at distance 0.0993.

## Source and rights

- Source: Hugging Face dataset `nvidia/Open-H-RF`, subset `mosaic-nuevosono`, pinned revision `4d1c88e8898a68f2d91e09c4b0259fc9638a72fc`
- Upstream: 9 zea v0.1.6 HDF5 files, 13,756,334,080 bytes, 1,010 frames; size and LFS sha256 of each file pinned in `acquisitions.tsv`
- License: CC BY 4.0. The pinned subset README declares `license: cc-by-4.0` and "Creative Commons Attribution 4.0 International (CC BY 4.0). Retain attribution and identify modifications when reusing the data." Every file carries `metadata/credit` = "Mosaic Intelligence - NuevoSono IVUS porcine dataset (CC BY 4.0)", which is checked per file.
- Safety: porcine animal study only, with no human subjects or PHI. Subject IDs are not emitted.
- Modification statement (in the manifest): subset of frames, raw_data only, blosc-decoded, HDF5 chunk padding dropped; values unchanged.

## Shape and conversion

One natural record is one IVUS frame, i.e. one full catheter rotation: `raw_data[frame]` = n_tx A-lines x 8,192 fast-time samples (8.19 us, about 6.3 mm depth). n_tx is 360 or 540 depending on the acquisition. In the source, a frame spans 2 or 3 HDF5 chunks of (1, 256, 8192, 1, 1).

`download.sh` range-reads 16 KiB metadata blocks in rounds, resolves the chunk B-tree with a pure-stdlib HDF5 walker, and then range-GETs only the 78 planned chunks (365,029,533 B). It never fetches a whole file. Each chunk is a blosc1 frame (flags 0x94: bitshuffle + zstd, typesize 4). Each block is decompressed with the `zstd` CLI and bit-unshuffled in pure Python. The chunks are concatenated in C order and cut to n_tx x 8,192. The rows past n_tx are verified all-zero chunk padding. The stored IEEE float32 values are written unchanged, little-endian.

Frame plan: `n_frames*k//(K+1)`, k = 1..K, with K = 4 for 360-line and K = 3 for 540-line acquisitions. The 360/540 groups share one series: same fast-time grid and units, only the angular sampling differs.

## Accepted output

- Acquisitions: 9 of 9 (3 untracked CCW `15_*`, 6 tracked CW `22_*`)
- Primary samples: 30 (18 x [540, 8192] = 17,694,720 B; 12 x [360, 8192] = 11,796,480 B)
- Primary values: 115,015,680
- Primary bytes: 460,062,720
- Median sample: 4,423,680 values
- Excluded frames: 0
- Value range: -0.99787 .. 0.98758; exactly one value at each frame's min and max
- Distinct bit patterns per frame: 249,395 - 489,921
- Zeros: 7,932 in total, at most 0.017% per frame; modal pattern at most 0.017% per frame
- Download: about 366 MB (chunks plus 1,149,318 B of metadata blocks, README and listing)

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` run by the judge: VERIFY OK, 30 samples, 9 acquisitions, 34 s.
- Width honesty: the values sit on a per-acquisition fine lattice (step 3.7e-7 to 1.43e-6, i.e. 1.27M-5.41M levels or 20.3-22.4 bits), with the deep noise floor spanning thousands of steps. These are not widened 16-bit codes, so float32 is the honest native width. Exponents spread over 2^-2..2^-13 and all 256 low-byte values occur.
- Decode correctness: in all 30 frames, A-line correlation across chunk boundaries (rows 255/256, 511/512) matches the within-chunk lag-1 correlation. verify independently rebuilds 4,096 bit patterns per frame from the zstd bit planes.
- Duplicates: all 14,040 A-lines are distinct, both whole and past sample 512.
- Structure: samples 0-1024 of every A-line carry a coherent transducer ring-down plus a fixed catheter/sheath echo (>95% coherent energy, template correlation 0.87-0.996 across acquisitions). This is natural IVUS physics covering about 12% of samples. Past sample ~1,024 the coherent share is 0.01-0.2: genuine tissue/blood speckle with RMS 0.003-0.09.
- Homogeneity: one instrument, field, unit and study. The noted variations are the ring-down level per session (min -0.83 / -0.92 / -0.998) and the hidden lattice step per acquisition (gain-like, far below the noise floor). Neither is a regime mix.
- Rights: the pinned README license text was read directly; no credentials appear in any script.
- Novelty: `novelty.py --url/--terms/--vocabulary/--type/--archive` found no IVUS anywhere, and ultrasound RF only at 16 bits (ulmshare). The descriptive measurement_type is set to the existing vocabulary term `ultrasound_rf_channel_data`; the manifest says `intravascular_ultrasound_rf`.
