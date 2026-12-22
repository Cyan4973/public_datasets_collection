# GrandTour Hesai XT32 lidar per-point intensity uint8 development

## Outcome

`hf_grandtour_hesai_xt32_lidar_point_intensity_u8` is accepted. It holds per-point return intensity, in native 8-bit units, from the Hesai XT32 32-beam mechanical lidar on the ETH RSL GrandTour ANYmal D legged robot. There is one sample per 10 Hz sweep.

The quantity is already in the corpus from other sensors: `boreas_velodyne_alpha_prime_intensity_u8` (Velodyne VLS-128 on a car) and `zenodo_livox_mid360_driving_reflectivity_u8` (solid-state, non-repetitive scan). This recipe adds a third vendor and a third platform, on off-road, alpine, urban and indoor missions. On the bytes, Strict v2 places it closer to an SRS spectrum band than to either lidar family, with verdict OK. The GrandTour source is already in the corpus through `hf_grandtour_anymal_anydrive_joint_position_f32`, but that recipe reads a different file (`anymal_state_actuator.tar`) holding a different quantity at a different width.

## Source and rights

- Source: Hugging Face `leggedrobotics/grand_tour_dataset`, pinned to revision `af6b6dd6f91696f8ec8c98134e195514834911b2`. The repo is not gated and not private.
- Files: `<mission>/data/hesai_points.tar` for 16 of the 48 missions that have this tar, at sorted indices round(i*47/15). Each tar's size and Git-LFS sha256 are pinned in `missions.tsv` and re-checked through the HF `paths-info` API before fetching.
- Transfer: 542,284,482 bytes of tar member ranges, against 35,375,124,480 bytes for the 16 whole tars, which are never fetched. Per mission the ranges are the middle intensity chunk, the two time chunks covering the same rows, and `valid/0.0`.
- License: CC BY-SA 4.0 for data. The project site grand-tour.leggedrobotics.com says: "All data is licensed under the Creative Commons Attribution-ShareAlike 4.0 International (CC BY-SA 4.0)", "allowing use in both academic and commercial projects". Software is under MIT.
- License conflict: the HF card YAML says `license: mit`, which is more permissive. The manifest follows the stricter data license, as the accepted GrandTour sibling does. The site's request not to weaponize legged robots is an encouragement, not a license term.

## Shape and conversion

Each `hesai_points.tar` is an uncompressed pax tar holding a zarr v2 group. Within it, `intensity` is `<f4` `[N, 69000]` with chunks `[512, 69000]`, and `time` is `<f8` with chunks `[256, 69000]`. `valid` is `<u4` `[N, 1]` and gives the point count per sweep. All arrays use blosc-lz4 with byte shuffle.

The recipe uses its own stdlib blosc/LZ4/tar decoder, which is self-tested on synthetic frames covering split, non-split, stored, memcpy, leftover and out-of-order blocks. It decodes the middle chunk (chunk index `nchunks // 2`, ranging from 2 to 9) and trims each 69,000-wide row to `valid[row]`. The padding contract is fatal on violation: the time row must be non-zero exactly over the valid span, and both time and intensity must be zero beyond it.

Each intensity value must be one of the 256 float32 bit patterns 0.0..255.0, and is mapped to that uint8 value. Values are not rescaled, clipped or reordered. Zero intensities inside a sweep are kept in place as real low-reflectance returns. One file is written per sweep, `<mission>_sweep<row:05d>.bin`, and sweeps are never concatenated. Ring, xyz and time are not emitted.

## Accepted output

- Missions: 16 pinned and 16 realized; none skipped by the header walk.
- Primary samples: 8,192 (16 x 512), with 0 excluded. The exclusion rules are: fewer than 1,000 points, one value at 80% or more of a sweep, or fewer than 16 distinct values.
- Primary values: 376,430,217
- Primary bytes: 376,430,217
- Sweep size: minimum 25,818 values, median 47,254.5 (upper median 47,256), maximum 57,114.
- Overall zero fraction: 7.93%; per mission it ranges from 1.6% to 33.1%.
- Aggregate decoded SHA-256, over the samples concatenated in index order: `9640e9f99daa265db7ac7988b30ffb9b56ce42044a89ee51991dbc562f2932ec`
- Strict v2 result:
  - verdict OK, with best_bf 1.757 (top op `zl.tokenize_numeric_sorted`) and gap_pct -1.28;
  - nearest family `tr_ood:srs_band_a_25_75mhz_u8`, at fdist 0.2099, d_bf 0.131 and c_top3 0.130, which is not a clone;
  - no redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **Verify:** I ran `bash staging/<id>/verify.sh` myself.
  - The selftest passed, then the script printed `verify_ok samples=8192 excluded=0 missions=16 total_values=376430217 median_values=47256 zero_fraction=0.0793`.
  - verify.py derives each sweep's length from the time row, not from `valid`. It re-widens the stored uint8 to float32 and compares exactly with the source floats, and re-applies the exclusion rules from source-float histograms.
  - `build.sh` reads only local range files.
- **Bytes:** I inspected the first, middle and last sweep of every mission, and a histogram subsampled across all missions.
  - Values: range 0-255, median 11, q99 58. Per sweep, H0 is 2.6-5.9 bits and the number of distinct values is 45-202.
  - Fill: the maximum modal fraction over all 8,192 sweeps is 0.541, so no sweep is fill-dominated.
  - Timestamps: decoded `t_first` values fall on the mission-name dates once converted from local CET/CEST to UTC. The gap between sweeps has a median of exactly 0.1000 s, which confirms that the blosc decode and the trimming are correct.
  - Uniqueness: all sha256 values are unique.
  - Correlation: with lzma, the incremental cost of the next sweep is 92-100% of its standalone size. One pair came in at 56%, in the night mission with 33% zeros. Consecutive sweeps are therefore correlated but not duplicates.
- **Rights:** I re-read the license on the project website, and confirmed through the HF API that the pinned revision has `gated=False`. I grepped the scripts and found no credentials.
- **Novelty:**
  - The term searches (hesai, xt32, grandtour, hesai_points) and the instrument and archive queries found nothing beyond the GrandTour joint-position recipe; the downstream corpus has no match.
  - The URL mode of `novelty.py` crashed with "Invalid IPv6 URL" on an unrelated recipe URL, so I grepped manifests directly; only the joint-position recipe references `grand_tour_dataset`.
  - Two 8-bit lidar intensity families already exist, so the novelty is labelled `new_content_same_modality`.
- **Notes:**
  - `scripts/__pycache__` reappears after each run because `python3 -I` ignores PYTHONDONTWRITEBYTECODE. It is gitignored, so this is harmless.
  - Each mission contributes one contiguous 51.2 s window. The recipe says so, and the 16 scenes give the family its diversity.
