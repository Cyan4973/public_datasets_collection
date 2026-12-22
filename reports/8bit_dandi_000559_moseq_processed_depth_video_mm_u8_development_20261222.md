# DANDI:000559 MoSeq processed depth video uint8 development

## Outcome

Accepted `dandi_000559_moseq_processed_depth_video_mm_u8`. Each sample is the first 100 s of moseq2-extract processed depth video from one open-field session. The source is the Datta lab dataset of Markowitz et al., "Spontaneous behaviour is structured by reinforcement without explicit reward" (Nature 614, 108-117, 2023). Each pixel is the height of a freely moving mouse above the arena floor, in mm. Frames come from a top-down depth camera at 30 fps, cropped to 80x80 px centred on the mouse and rotated to its heading.

The corpus already has depth maps:
- 16-bit: Kinect depth (`tum_rgbd_depth_u16`) and BOP rendered or structured-light depth;
- 8-bit: pavement laser range images (local `hf_3dcrack_gatech_pavement_laser_range_images_u8`, downstream `pavement_range_image_u8`).

This family is a **new source** within depth imagery: object-centred, floor-referenced animal-behaviour depth crops with a sparse zero background. Strict v2 measures it as OK.

## Source and rights

- Source: DANDI Archive dandiset 000559, published (immutable) version `0.261113.1911`.
  - 4,425 files: 1,942 NWB and 2,483 AVI.
  - DOI `10.48324/dandi.000559/0.261113.1911`.
- Access: anonymous HTTPS range GETs on the content-addressed S3 blobs `https://dandiarchive.s3.amazonaws.com/blobs/...` of 36 pinned NWB assets.
  - Each 206 response must carry the exact `Content-Range START-END/<pinned size>` and the pinned DANDI etag.
  - Each asset's version-scoped JSON must match the pinned path, size, dandi-etag, sha2-256 and blob URL.
- License: CC BY 4.0. The version metadata declares `"license": ["spdx:CC-BY-4.0"]` and access `dandi:OpenAccess`. download.sh re-checks both on every run, and the manifest keeps the DANDI citation and the paper reference.
- Safety: laboratory mice only; the crops contain only the mouse body. No personal data.

## Shape and conversion

- Source field: `/processing/behavior/moseq_extract_group/processed_depth_video/data`.
  - It is an `ndx-depth-moseq` `DepthImageSeries` described as "3D array of depth frames (nframes x w x h, in mm)".
  - Unit `millimeters`, conversion 1.0, offset 0.0.
  - Stored as `H5T_STD_U8LE [T, 80, 80]`, chunked `[chunk_t, 5, 5]`, deflate level 4 only.
- Pinned extraction parameters, the same in every kept file (`MoSeqExtractParameterGroup`): crop 80x80, `max_height` 100, `min_height` 10, `fps` 30, `frame_dtype` uint8.
- Natural record: one session, 53,552-134,333 frames (345-860 MB raw). That is too large to keep whole, so each sample is the session's first 3,000 frames (100.0 s), stored frame-major `[3000, 80, 80]`.
- Deviation from the screener's sketch: `chunk_t` is h5py's per-file auto-chunk length (3,347-5,058 here), not a constant 3,376.
  - The recipe fixes the sample length at 3,000 frames, which one chunk row covers in every selected file, rather than letting sample length follow a storage artefact.
  - I judged this the right call.
- Decode, pure stdlib:
  - The HDF5 subset reader is identical to the accepted dandi_002050 one apart from its docstring.
  - A pruned walk of the v1 chunk B-tree finds the 256 prefix tiles.
  - Each tile is zlib-inflated to exactly `chunk_t*25` bytes and copied unchanged to `[t0+t, y0+i, x0+j]` for t0+t < 3000.
  - No rescaling, re-gridding or re-encoding.
- Selection (content-blind, `scripts/discover.py`): behaviour NWB files only.
  - Velocity-modulation: all 9 subjects.
  - Reinforcement-photometry: all 8 subjects.
  - Reinforcement: every 3rd of 28 subjects (10).
  - Photometry: every 2nd of 18 subjects (9).
  - For each mouse, the first session of that family in asset-path order. All 36 first candidates passed the structural pins.
- Excluded: syllable labels, which are categorical state codes and are left out so the family stays one quantity. Also excluded: loglikelihood video, kinematics, photometry/optogenetics series, AVI videos, and the remaining frames and sessions.

## Accepted output

- Primary samples: 36 (36 different mice; 9 velocity-modulation, 8 reinforcement-photometry, 10 reinforcement, 9 photometry)
- Primary values / bytes: 691,200,000 (uint8)
- Sample size: 19,200,000 values each (median 19,200,000)
- Sessions dropped by the shared drop rule (<1% nonzero or <20 distinct values): 0
- Value range: 0-100 in every sample; 100-101 distinct values per sample, 101 for the series
- Zero fraction: 0.789-0.905 per sample, 0.8646 overall
- Nonzero distribution: mean 24.3 mm; p10/p25/p50/p75/p90/p99 = 4/11/24/34/43/76 mm; per-sample body modes 29-35 mm; values of 100 ≤0.022%
- Download on disk: 136,823,997 B
  - 593 HDF5 metadata blocks, 38,862,848 B;
  - 45 coalesced chunk spans, 96,716,757 B, of which 92,529,735 B are chunk payload.
  - 9,216 prefix chunks are pinned in `chunks.tsv`.
  - Whole files (10.1 GB) are never fetched.
- Strict v2: OK.
  - best_bf 10.83, top op `zl.sparse_num`; gap_pct 3.1.
  - Nearest family is `local:household_power_uci:power_kitchen` at fdist 0.232 (above 0.15).
  - Redundant series, sibling clones and interleave warnings are empty.
  - Fill warning: mode share 0.91 (justified below).

## Judge checks

- `gate.py`: PASS with no warnings. 691,200,000 values, 36 samples, median 19.2 M values, width 8.
- `verify.sh`: I re-ran it; exit 0 ("verify ok samples=36 dropped=0 bytes=691200000 families=4").
  - The verifier re-cuts each chunk from the cached spans and inflates it with plain zlib.
  - It reassembles frames in a separate loop and byte-compares all 36 samples, plus index fields, duplicates, stray files and manifest totals.
  - build.sh and verify.sh use local files only; curl appears only in download.sh/range_lib.sh and in the author-time discover.py.
- Independent layout cross-check: I fetched the Neurosift LINDI reference for asset a28b4d50. All 256 pinned prefix chunks match LINDI exactly in address and stored size, and LINDI gives shape [54003,80,80] and chunks [3376,5,5]. The candidate card quoted a different offset (2294375 / 49,274 B) for chunk 0.8.8; LINDI gives 2342407 / 50,077 B, matching the recipe, so the card figure was a scout error.
- Bytes (all 36 samples):
  - ASCII renders show a heading-aligned, horizontally elongated mouse.
  - The nonzero centroid is near (40,40).
  - No all-zero frames and no identical consecutive frames.
  - Mean neighbour differences across 5x5 tile boundaries equal those inside tiles, so there are no tile seams and the assembly is correct.
  - Values 1-9 (21% of nonzero pixels) decay smoothly from 1 to 9 and are always adjacent to nonzero pixels. This is the interpolation fringe of moseq2-extract's crop/rotation: native, not noise or a remap.
- Fill warning: zero is moseq2-extract's background outside the mouse. It is the defining sparse-ring regime of this material, not padding or a missing-value sentinel, so it is justified.
- Homogeneity:
  - Identical pinned extraction parameters, unit, dtype and tiling in every file.
  - distant_depth (689-708 mm) affects only the upstream background subtraction.
  - Per-sample statistics overlap across all four experiment families.
- Rights: I read the cached and the live version JSON: CC-BY-4.0, dandi:OpenAccess. No credentials in any script.
- Novelty: novelty.py --terms (moseq, 000559, markowitz, processed_depth, depth crop) found only this candidate. --type/--archive gave 0 same-type, 0 same-line, 0 same-archive. novelty.py --url crashes with "Invalid IPv6 URL" for every URL (tool bug), so I checked URLs by grep of manifests and the registry.
- Cosmetic, not blocking:
  - The README and the builder summary give the per-sample zero fraction as 0.828-0.901; the realized range is 0.789-0.905 (the overall 0.865 is correct).
  - The download.sh header comment says "34 pinned" sessions; 36 are pinned.
  - The moseq_depth.py docstring gives stale ranges for chunk_t (3,372-5,062) and session length (54,000-81,000 frames). The manifest has the correct 3,347-5,058 and 53,552-134,333.
  - The README's download figure (136,999,509 B) differs slightly from the 136,823,997 B now on disk.
