# Sentinel-3 OLCI L2 WFR WQSF flag word uint64: development report

## Outcome

Accepted `mpc_sentinel3_olci_wfr_wqsf_flag_word_u64`. It collects the native uint64 `WQSF` per-pixel water classification, quality and science flag word of the Copernicus Sentinel-3 OLCI Level-2 water full-resolution product (OL_2_WFR, EUMETSAT marine processor). Each sample is one complete 3-minute frame.

How this differs from neighbouring families:
- **OLCI LFR LQSF u32:** `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32` is the land product's flag word. It has a different member (`lqsf.nc`), a different processor (ESA land IPF), a 25-bit table, and is 32-bit.
- **OLCI WFR CHL u8:** `mpc_sentinel3_olci_wfr_chl_oc4me_u8` is the same product type but a different member file (`chl_oc4me.nc`), an older baseline (003.05.01) and different granules.
- **Other QA-bitfield rasters:** MOD09A1 state u16, GOES PQI u32, TROPOMI quality flags u32, and the JWST/HST/SPHEREx/PS1 detector masks. All are at 16 or 32 bits.
- **No 64-bit packed flag or bitfield family exists locally or downstream.**

Strict v2 measured **OK**:
- The nearest feature neighbour is `appliances_energy_uci:appl_visibility` (fdist 0.297), which has no 64-bit compression match.
- The best depth-3 bruteforce ratio is 9.85 (top operation `zl.tokenize_numeric_sorted`), and the production gap is −0.82 %.
- There are no redundant series, sibling clones, fill warnings or interleave warnings.

Novelty is labelled `new_content_same_modality`. It is the first QA bitfield at 64 bits, but the modality already exists at 16 and 32 bits.

## Source and rights

- **Source:** Microsoft Planetary Computer STAC collection `sentinel-3-olci-wfr-l2-netcdf`, container `sentinel3euwest/sentinel-3`, asset `wqsf` (the `wqsf.nc` member of each SAFE product).
- **Pinning:** 18 exact items, ranks 1..3 for each of six water-regime slots. Each href, size and MD5 is pinned; the MD5 equals both the STAC `file:checksum` and the Azure Content-MD5.
- **Download:** 342,298,480 B.
- **Access:** an anonymous short-lived Planetary Computer SAS, fetched at run time, refreshed on retry, never logged.
- **License:** the European Commission legal notice on Copernicus Sentinel data (Regulation (EU) 377/2014, Delegated Regulation 1159/2013). It gives free, full and open access and grants reproduction, distribution, communication to the public, and adaptation/modification.
- **Attribution:** "Contains modified Copernicus Sentinel data 2026".
- **STAC license field:** reads "proprietary" and is not relied on. This is the same evidence chain as the accepted OLCI WFR, LFR and SRAL recipes.

## Shape and conversion

**Natural record:** one OL_2_WFR 3-minute daytime frame's `WQSF` raster, `[4090|4091][4865]`, emitted whole in C order, little-endian. It is never cropped or tiled.

**Source encoding:**
- HDF5 uint64 (netCDF4, superblock v2), chunked 585×695 (7×7 = 49 chunks, with a padded bottom-edge chunk), shuffle(8) + deflate level 2.
- The 57 `flag_masks` occupy bits 0..56 and are listed out of bit order. Bits 32..40 are annotations (ALPHA, HIGH_ABS_WATER, CHLOR_A_TURBID, UNCORR_GLINT, OWC_LOW_PROB, ABSOA, MIXR1, TURBID_WATER, HIGH_AOT); bits 41..56 are the per-band negative-reflectance flags RWNEG_O1..O21.
- There is no `_FillValue`, scale or offset.

**Decode:** pure-stdlib Python.
- `h5lite.py` comes from the accepted LQSF recipe; its code is unchanged and only the docstring differs.
- `wqsf.py` walks the v1 chunk B-tree, then inflates, unshuffles (8-byte elements) and clips the edge chunk.
- The words are written unchanged.

**Homogeneity:**
- Every file is IPF-OL-2 08.01, baseline OL__L2M.004.01.00, centre MAR, NT timeliness. The 57-entry table is checked in download, build and verify.
- 08.00 / 004.00.00 (56-entry table, bits shifted) and 004.02.00 are excluded.
- S3A and S3B run the same processor.

**Selection (STAC):**
- One slot per water regime, each with a bbox and date window.
- Descending passes, `s3:saline_water ≥ 50`, `eo:cloud_cover ≤ 40`, footprint centre inside the slot box, full-length shape.
- Ranked by cloud ascending, then saline water descending, then id.

**Content rule (identical in build and verify):**
- modal-word share ≤ 0.40
- ≥ 35 % of words using bits 32..56
- ≥ 10,000 distinct words
- Any word with bits 57..63 set is fatal.

## Accepted output

- **Samples:** 6, all rank 1. No backup was used, nothing was rejected, and no slot is empty.
- **Slots:**
  - north_pacific_gyre: S3B, 2026-07-10
  - mediterranean: S3B, 2026-09-17
  - yellow_east_china_sea: S3B, 2026-10-07
  - amazon_plume: S3B, 2026-09-24
  - arabian_sea_gulfs: S3A, 2026-10-11
  - patagonian_shelf: S3B, 2026-11-09
- **Shapes:** four 4091×4865 rasters (159,221,720 B each) and two 4090×4865 (159,182,800 B each).
- **Primary values:** 119,406,560 uint64.
- **Primary bytes:** 955,252,480.
- **Upper-word share** (words with any of bits 32..56 set): 0.487–0.864 per sample, 0.699 overall.
- **Per-bit shares across all samples:**
  - RWNEG_O21 (bit 56): 0.376
  - RWNEG_O12/O16/O17/O18: 0.22–0.24 each
  - RWNEG_O7..O11: 0.04–0.055
  - ANNOT_MIXR1: 0.104
  - OWC_LOW_PROB: 0.076
  - UNCORR_GLINT: 0.068
  - HIGH_ABS_WATER: 0.014
- **Modal word:** `0x4` (land) or `0x8` (cloud), share 0.054–0.242.
- **Distinct words per sample:** 69,908–143,384.
- **Word range:** min `0x1`, max `0x1ffffd27b5c8024`. Zero words: 0. Words with bits 57..63 set: 0.
- **Duplicates:** all 6 sample SHA-256 values are distinct.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself and it succeeded: 6/6 ok, rejected=0, 17 s.
- **Independent decode:** in `/tmp`, using only `zlib` and `struct`, I scanned the raw files for v1 `TREE` raw-data-chunk leaves, then inflated, unshuffled, placed and clipped the chunks. It reproduced the North Pacific (4091 rows, S3B), Mediterranean (4090 rows, S3B) and Arabian Sea (S3A) samples byte for byte, with 49/49 chunks each.
- **Semantics:**
  - WATER and LAND never occur together.
  - The WATER/LAND/CLOUD shares match STAC, for example Mediterranean 0.609/0.312/0.082 against 61/31/8.
  - Column 0 is INVALID (the swath edge).
  - Byte 7 is only 0 or 1.
  - The glint-only word `0x800000000` lies entirely in the eastern 20–30 % of the swath, as OLCI's westward tilt predicts. This rules out a byte-lane swap.
- **Chunk seams:** horizontal equality at the 695-column seams lies within the d±1/±2 neighbouring-column range for every sample.
- **Width honesty:** native uint64 in the source, not widened. The upper word carries genuine retrieval annotations.
- **Rights:** I fetched the legal-notice PDF at the manifest URL and inflated its text; the grant and attribution quotes are confirmed. A grep found no `sig=`, keys or credentials in scripts or logs.
- **Novelty:**
  - `--terms`: self and the CHL u8 recipe only (a different member file); nothing downstream.
  - `--url` crashes on a malformed URL in an existing manifest (a known tool bug), so I grepped `datasets/` and the registry manually.
  - `--type`: u16/u32 only. `--instrument`: 0.
  - No 64-bit flag or bitfield family exists in the local 64-bit list or in `transformer/source_data/64`.
- **Flag material vs helper mask:** WQSF is accepted as primary because:
  - it is a separately published product member (its own STAC asset and title)
  - it is source-native uint64, with no local derivation
  - direct precedents exist: the accepted LQSF u32, MOD09A1 state u16, GOES PQI u32 and TROPOMI quality-flag u32 recipes
- **Volume:** 6 samples is near the soft minimum. Each frame is about 159 MB, so 6 is the most whole frames that fit under the 1 GB cap without tiling (collect-not-prepare), as with LQSF (12) and GOES PQI (8). The six regimes come from disjoint seas.
- **Notes, not blocking (the bytes are unaffected):**
  - The card's 08.00 / 004.00.00 / 56-bit description was corrected by the builder to 08.01 / 004.01.00 / 57 bits, and the files confirm it.
  - The content-rule thresholds are the builder's own. They were never decisive, since all rank-1 frames passed.
  - The 12 backup files (about 230 MB) are downloaded but unused.
  - Selection favours water-dominated frames by design, which is documented in the README.
