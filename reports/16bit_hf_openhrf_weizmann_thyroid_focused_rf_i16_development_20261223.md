# Open-H-RF Weizmann SAMPL thyroid focused-transmit RF int16 development

## Outcome

Accepted `hf_openhrf_weizmann_thyroid_focused_rf_i16`. It holds raw pre-beamformed per-element ultrasound RF channel data from clinical focused-transmit (line-by-line) B-mode thyroid scans of adult volunteers. The source is the Weizmann Institute SAMPL Lab subset (`weizmann-sampl`) of NVIDIA's Hugging Face dataset `nvidia/Open-H-RF`.

This is new content in a known modality. Open-H-RF already contributes four local families:
- ulmshare: plane-wave IQ
- us4us: ring USCT through-transmission
- twente: passive cavitation receive
- nuevosono: IVUS, f32

None of them is conventional linear-array pulse-echo RF with focused transmits. This subset differs in contributor, system (Vantage 128), probe (L11-5v), transmit scheme and anatomy. Strict v2 measures it as distinct (OK): the nearest family is `cxc_chandra_acis_evt1_faint_phas_island_i16` at fdist 0.198, and the nearest Open-H-RF sibling is at about 0.40.

## Source and rights

- **Source:** `https://huggingface.co/datasets/nvidia/Open-H-RF/tree/385b5b783dbbbff87dcc12c7af7a025ae39b5cd1/weizmann-sampl`. That folder has 30 zea v0.1.6 HDF5 files of 1.2 to 21 GB each. All 30 are pinned by size and LFS sha256 in `files.tsv`.
- **License:** CC BY 4.0.
  - The subset README YAML says `license: cc-by-4.0`.
  - Its "License / Terms of Use" section says "Creative Commons Attribution 4.0 International (CC BY 4.0). Retain attribution and identify modifications when reusing the data."
  - The top-level card at the same revision says `license: cc-by-4.0` and "ready for commercial or non-commercial uses".
- **Attribution:** Yonina C. Eldar, Adi Wegerhoff, Ditza Auerbach (SAMPL Lab, Weizmann Institute of Science). The modification statement is in the manifest.
- **Human data:**
  - Upstream, the scans were taken under an IRB-approved protocol with informed consent, and subjects are identified only by a de-identified code with no acquisition timestamp.
  - The recipe emits acoustic voltage samples only and never reads `metadata/subject/*`.

## Shape and conversion

- **Upstream array:** `tracks/track_0/data/raw_data` has shape (n_frames, 128 transmits, 2176 axial, 128 elements, 1). It is int16, chunked (1, 15, 2176, 128, 1), with blosc filter 32001 (bit-shuffle + zstd, typesize 2).
- **Sample:** one complete stored chunk, `raw_data[frame, 60:75, :, :, 0]`, for frames n·k//4 (k = 1, 2, 3) of each of the 29 files with n_ax = 2176. Chunk index 4 of 9 is the central aperture, the same in every sample.
- **Excluded file:** `30_1.hdf5`, for its n_ax 2048 and 16-transmit chunk geometry.
- **Download:** HDF5 metadata is resolved by range-reading 64 KiB blocks, then each chunk is fetched by one HTTP range request.
- **Decode:** blosc-decoded with the zstd CLI plus a pure-Python bit-unshuffle, and written verbatim as little-endian int16 in the stored order (transmit, axial, element). There is no demodulation, decimation, beamforming or reordering.
- **Dropped frames:** a content screen exists for Verasonics transfer drops. It fired on none, so every sample is a base frame.

## Accepted output

| Item | Value |
|---|---|
| Primary series | `weizmann_thyroid_focused_rf_i16` (int16 LE) |
| Samples | 87 (29 files × 3 frames) |
| Values per sample | 4,177,920 (15 × 2,176 × 128) |
| Bytes per sample | 8,355,840 |
| Primary values | 363,479,040 |
| Primary bytes | 726,958,080 |
| Chunk transfer | 345,182,681 bytes |
| Metadata transfer | 8,327,350 bytes |
| Global value range | -16,011 .. 16,010 |
| Per-sample stdev | 78.3 to 529.5 |
| Per-sample distinct values | 3,495 to 15,194 |
| Median \|x\| per sample | 2 to 52 |
| p99 \|x\| per sample | 329 to 2,309 |
| Zero values (total) | 15,337,844 |
| Dropped / fallback frames | 0 / 0 |
| Strict v2 | OK (best_bf 1.958, `zl.tokenize_numeric_sorted`, gap -0.46%) |
| Nearest family | `cxc_chandra_acis_evt1_faint_phas_3x3_i16` (fdist 0.198, d_bf 0.066) |

## Judge checks

- **gate.py:** `python3 tools/autocollect/gate.py staging/hf_openhrf_weizmann_thyroid_focused_rf_i16` returned PASS with no warnings.
- **verify.sh:** I ran it myself. It returned `VERIFY OK samples=87 bytes=726958080 files=29 bitplane_probes=900986 dropped_frames=0 fallback_samples=0`.
- **build.sh:** it reads only local files. `zea_h5.py` is the accepted twente/us4us/ulmshare reader; only the docstring differs.
- **Independent decode:** I parsed the blosc header and block table of `28_1_f0116.blosc` with my own `struct` code, ran zstd, and did my own bit-unshuffle. The output equals the built sample byte for byte.
- **Byte inspection** (1_1 f130, 28_1 f116, 27_1 f126, 4_1 f37):
  - **RF period:** lag-2 axial correlation is -0.75 to -0.81 and lag-5 is +0.74 to +0.80, which fits about 4.1 samples per cycle (31.25 / 7.6 MHz).
  - **Depth profile:** a ringdown and shallow tissue at 200 to 1,500 counts RMS, decaying to a 3-5 count floor at depth.
  - **Aperture:** adjacent-transmit correlation is 0.75 to 0.80, and the per-element energy centroid moves about 1 element per transmit, around elements 57 to 87. That confirms transmits 60-74 at the central aperture.
  - **Width:** the gcd of values is 1, the odd share is 0.50, and up to 113 distinct high bytes are used. This is honest int16 with no widening.
  - **28_1 f116:** a frame that looks like the probe was off the skin (ringdown only, then a 2.5-count noise floor, 15.6% zeros). It is a genuine recording and is retained.
- **Duplicates:** frames n/4 apart from the same subject correlate at 0.005 in tissue, so there are no near-duplicates. The build and verify scripts reject identical sha256 values.
- **Novelty:**
  - `novelty.py --terms weizmann thyroid weizmann-sampl L11-5v` found no other recipe, registry or downstream hits.
  - `--type ultrasound_rf_channel_data` lists the four Open-H-RF siblings, none with this instrument line.
  - `novelty.py --url` crashed in its URL parser on some existing recipe's URL ("Invalid IPv6 URL"). That is a tool bug. I checked URL reuse by grep instead and found no `weizmann-sampl` in `datasets/`, `attempts/dataset_status.tsv` or the ledger.
- **Rights:** I read the cached subset README and range-read the live top-level README at the pinned revision. Both say CC BY 4.0. No credentials appear in any script.
- **Size:** 727 MB is larger than the sibling Open-H-RF families (392 to 478 MB) but within the 1 GB cap. It buys full subject coverage (29 subjects × 3 frames), so I did not ask for a repair.
