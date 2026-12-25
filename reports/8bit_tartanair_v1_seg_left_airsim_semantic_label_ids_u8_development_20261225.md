# TartanAir V1 left-camera AirSim segmentation IDs uint8 development

## Outcome

Accepted `tartanair_v1_seg_left_airsim_semantic_label_ids_u8` from the official CMU AirLab TartanAir V1 release on the Hugging Face hub, pinned at revision `65e00180ea952475878a748543e11e9ec20beaac`.

This family is distinct from the accepted `tartanair_optical_flow_f32`. That recipe range-extracts float32 dense optical-flow tensors from the `flow.zip` archives. This one range-extracts the uint8 per-pixel object-ID maps that the AirSim segmentation camera renders, from the separate `seg_left.zip` archives. The quantity, archives and width are all different.

This is new content in an existing modality (2D uint8 label maps, next to COCO panoptic, CaFFe, SAROS and FreeSurfer aseg), not a new modality. Its distinguishing traits: simulator-rendered rather than annotated, a fixed 480x640 camera geometry, environment-specific mesh-ID alphabets spread over 0-255, and frames drawn from video trajectories.

## Source and rights

- Source: `theairlabcmu/tartanair` (HF dataset repo used by the official `castacks/tartanair_tools` downloader), revision `65e00180ea952475878a748543e11e9ec20beaac`
- Archives: 36 `<env>/<Easy|Hard>/seg_left.zip`, 4,041,362,464 bytes, each pinned in `sources.tsv` by size, LFS sha256 and xet hash
- Range traffic actually fetched: 563 requests, 45,550,403 bytes in the download directory (tails, central directories, member spans)
- License: the project page "Term of use" says "This work is licensed under a Creative Commons Attribution 4.0 International License." The HF card front matter says `license: bsd-3-clause`. CC BY 4.0 attribution (Wang et al., IROS 2020, arXiv:2003.14338) is followed.

## Shape and conversion

Each natural record is one rendered left-camera segmentation frame. Upstream stores it as a `.npy` member (`'|u1'`, shape (480, 640), C order) inside a classic DEFLATE ZIP.

`download.sh` fetches each archive tail, the exact central directory, and the exact local-header-plus-DEFLATE span of each candidate. It checks every response: 206 status, exact Content-Range, resolver `x-repo-commit`, and `x-linked-etag` equal to the pinned sha256.

`build.sh` re-derives the deterministic selection from the cache and raw-inflates each member (it must end exactly at the compressed size). It checks the CRC32 and parses the `.npy` header from its declared length, then writes the 307,200 element bytes unchanged. IDs are not remapped.

Selection works as follows. In each archive, 12 slots are spread over the sorted trajectories, each slot taking the centre of an equal window. A candidate whose most frequent ID covers 80% or more of the frame is skipped in favour of the frame 10 positions later, with at most 16 tries. The skips were mostly endofworld, office and office2 views of one wall or sky. The selection is pinned as `selection.lock.tsv`.

## Accepted output

- Archives: 36 (18 environments x Easy/Hard), 24 frames per environment
- Trajectories: 325
- Primary samples: 432
- Primary values = bytes: 132,710,400
- Sample size: 307,200 values (480 x 640), uniform
- Dominated candidates skipped: 59 in 20 slots (endofworld 16, office 12, office2 11, ocean 6, soulcity 6, others 3 or fewer); fallback slots: 0
- Top-ID share per frame: min 0.111, median 0.471, max 0.797
- Distinct IDs per frame: min 2, median 17, max 89; 182 distinct IDs overall, global range 0-255
- Aggregate SHA-256 of samples in index order: `267d0645a50d7d526fc36916b55bae740efba6ee4020334cb10ebe5347c65fb8`
- Strict v2: OK. Nearest is `coco_panoptic_val2017_labels_u8:coco_panoptic_category_id_u8` (fdist 0.1467, d_bf 0.0214, c_top3 0.226, gap -3.66 vs -0.25), not a clone. Best bf 58.9 (top op `zl.range_pack`), mode share 0.72.

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`: succeeded (samples=432, bytes=132,710,400, fallback_slots=0), and the selection matches `selection.lock.tsv`. I read `tartanair_seg.py` in full: build and verify use only cached local files.
- Independent decode: for 3 samples I parsed the local header with `struct`, raw-inflated with `zlib`, and checked the CRC32 against the CD and the `.npy` header (`'|u1'`, (480, 640), 128-byte prefix). Each payload equals the stored sample byte for byte.
- Byte statistics on real samples: edge rates 0.1-13%, zlib 10-220x, top-5 IDs per frame plausible. Max same-trajectory pixel equality is 0.785, so no near-duplicates. Easy/Hard ID-set Jaccard is 0.64-1.00 per environment (consistent per-environment mesh IDs). False-colour renders of 4 frames show genuine scene segmentation.
- Rights: I fetched the project page (CC BY 4.0 sentence present) and the HF API (`bsd-3-clause`, ungated, public, head still 65e00180). No credentials in any script.
- Novelty: `novelty.py --terms` matches only the flow families (local and downstream). `--type/--instrument/--archive` gives 17 segmentation_label_map members, 0 with the same instrument line, and 1 in the same archive (the flow recipe). `--url` crashes on a malformed URL in an unrelated recipe; a manual grep found `theairlabcmu` only in `tartanair_optical_flow_f32`.
- Minor text errors, not blocking: the manifest's deterministic_notes say skipped views are "mostly in ocean", but realized skips are mostly endofworld/office; semantic_meaning says "typically 3-90" IDs, but the realized minimum is 2. The README records the correct realized statistics.
