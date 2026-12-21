# Sentinel-3A OLCI L2 LFR LQSF flag word uint32: development report

## Outcome

Accepted `mpc_sentinel3_olci_lfr_lqsf_flag_word_u32`: the native uint32 `LQSF` per-pixel land classification, quality and science flag word of the Copernicus Sentinel-3 OLCI Level-2 land full-resolution product (OL_2_LFR). Each sample is one complete granule.

How this differs from neighbouring families:
- **OLCI WFR chl u8:** the only other local OLCI family, `mpc_sentinel3_olci_wfr_chl_oc4me_u8`, is the marine product (WFR) with a different member (`chl_oc4me.nc`) and 8-bit log-chlorophyll codes.
- **MOD09A1 state u16:** the only local packed QA-word raster, `mpc_modis_mod09a1_sur_refl_state_500m_u16`, is 16-bit, from MODIS, with a different flag table.
- **No local 32-bit packed flag raster exists.**

Strict v2 measured **OK**: the nearest family is `tr_train:coco_panoptic_segment_id_u32` at fdist 0.397, with best_bf about 60× and top operation `zl.delta_int`. There are no redundant series, sibling clones, fill warnings or interleave warnings.

Novelty is labelled `new_content_same_modality`. The scout's `new_modality` overclaims, because packed QA-bitfield rasters already exist at 16 bits.

## Source and rights

- **Source:** Microsoft Planetary Computer STAC collection `sentinel-3-olci-lfr-l2-netcdf`, container `sentinel3euwest/sentinel-3`, asset `lqsf` ("Land quality and science flags").
- **Pinning:** 24 exact items (rank 1 plus a rank-2 backup per month, 2025-12..2026-11). Each href, size and MD5 is pinned; the MD5 equals both the STAC `file:checksum` and the Azure Content-MD5.
- **Download:** 115,488,291 B.
- **Access:** an anonymous short-lived Planetary Computer SAS, fetched at run time, refreshed on retry, never logged.
- **License:** the European Commission legal notice on Copernicus Sentinel data, under Regulation (EU) 377/2014 and Delegated Regulation 1159/2013. It gives free, full and open access and grants reproduction, distribution, communication to the public, and adaptation/modification.
- **Attribution:** "Contains modified Copernicus Sentinel data 2025-2026".
- **STAC license field:** reads "proprietary" and is not relied on. The same evidence chain is accepted for the OLCI WFR and SRAL recipes.

## Shape and conversion

**Natural record:** one OL_2_LFR 3-minute daytime frame's `LQSF` raster, `[4090|4091][4865]`, emitted whole in C order, little-endian.

**Source encoding:** HDF5 uint32 (netCDF4, superblock v2), chunked 819×973 or 818×973 (a 5×5 grid of 25 chunks), shuffle(4) + deflate. The 25 `flag_masks` occupy bits 0..24, listed out of bit order. There is no `_FillValue`, scale or offset.

**Decode:** pure-stdlib Python. `h5lite.py` comes from the accepted OLCI WFR recipe, unchanged apart from its docstring; `lqsf.py` adds B-tree chunk decode, inflate, unshuffle and edge clip. The words are written unchanged: no bit splitting, masking, remapping or cropping.

**Selection (STAC metadata):**
- Sentinel-3A, descending (daytime), NT, `_PS1_O_NT_003.SEN3`.
- `s3:land ≥ 50`, `20 ≤ eo:cloud_cover ≤ 50`, `s3:saline_water ≤ 5`, full-length shape.
- Ranked by land descending, then cloud ascending, then id. Ranks 1 and 2 are pinned.

**Content rule (identical in build and verify):**
- modal-word share ≤ 0.70
- ≥ 5 % of words ≥ 65536
- ≥ 20 distinct words
- If rank 1 fails, the rank-2 backup is used. Any word with bits 25..31 set is fatal.

## Accepted output

- **Samples:** 12, all rank 1. No backup was used, no month is empty, and nothing was rejected.
- **Shapes:** ten 4091×4865 rasters and two 4090×4865 (2026-07, 2026-09).
- **Primary values:** 238,822,850 uint32.
- **Primary bytes:** 955,291,400. The rule bounds this at 955,354,320.
- **Per-sample sizes:** 79,610,860 B (4091 rows) or 79,591,400 B (4090 rows).
- **Modal-word share:** 0.192–0.612, median 0.54. The modal word is `0x4` (clear land) in 8 samples and `0x142004` (bright land, OTCI fail) in 4.
- **Distinct words per sample:** 73–220.
- **Share of words ≥ 65536:** 0.142–0.719.
- **Word range:** min 1, max `0x1723044`. Zero words: 0. Words with bits 25..31 set: 0.
- **Baselines:** `OL__L2L.003.00.01` for 10 samples, `.003.00.02` for 2 (2026-10, 2026-11).
- **Duplicates:** all 12 sample SHA-256 values are distinct.

## Judge checks

- **Gate:** `gate.py` passed with no warnings.
- **verify.sh:** I re-ran it myself and it succeeded: 12/12 ok, rejected=0, 17 s. Verify re-checks each sample against the shuffled chunk planes on a separate decode path and compares the index, the build summary and the manifest totals.
- **Independent decode:** in `/tmp`, using only `zlib` and `struct`, I wrote a decoder that scans the raw file for v1 `TREE` raw-data-chunk nodes and then inflates, unshuffles and places the chunks. It reproduced the 2025-12, 2026-07 (4090-row) and 2026-11 samples byte for byte.
- **Chunk seams:** neighbour equality across the 973-column and 818/819-row seams is 0.89–0.96, indistinguishable from the interior.
- **Bytes:** I decoded all 12 samples with stdlib.
  - LAND and WATER never occur together.
  - Column 0 is INVALID (the swath edge).
  - LAND ≈ 0.72–0.77, CLOUD ≈ 0.20, INVALID ≈ 0.035.
  - The GIFAPAR/OTCI class bits dominate the desert frames (Jan, Feb, Oct, Nov).
  - INLAND_WATER is high in 2026-10/11, consistent with Caspian-region passes.
  - Horizontal neighbour equality is about 0.84–0.97, a run-heavy raster.
  - The upper bytes are genuinely used, so this is not a widened u16.
- **Rights:** I fetched and read the Copernicus legal-notice PDF at the manifest URL. A grep found no credentials, `sig=` or keys in scripts or logs.
- **Novelty:**
  - `novelty.py --terms` (lqsf, OL_2_LFR, olci-lfr, GIFAPAR, OTCI, ...): self-matches and substring hits only; nothing downstream.
  - `--url` crashes on a malformed URL in an existing manifest (a known tool bug), so I grepped `datasets/` and the registry manually; there is no OL_2_LFR or lqsf hit.
  - `--type`: only MOD09A1 state u16. `--instrument`: 0. `--archive`: only OLCI WFR chl u8.
- **Flag material vs helper mask:** `pipeline/priorities.md` favours magnitude-bearing integers at 32 bits, so this is a judgment call. It is accepted as primary because:
  - LQSF is a separately published product member (`lqsf.nc`, its own STAC asset and title) and the land product's classification and retrieval-class output, not a mask attached to another emitted primary.
  - It is source-native uint32, with no local derivation.
  - The accepted MOD09A1 state word (16-bit) is direct precedent, and categorical u32 rasters exist in the reference pools (COCO panoptic, Janelia segmentation).
  - Strict v2 confirms it is a distinct regime.
- **Volume:** 12 samples is below the soft guideline of about 20. Each natural granule is about 80 MB of uint32, so 12 is the most whole granules that fit under the 1 GB cap, and tiling is excluded by collect-not-prepare.
- **Documentation errors, not blocking (the bytes are unaffected):**
  - The manifest resource `notes`, `[processing] summary` and `conversion` all say "30 chunks". The files have 25 (5×5); `lqsf.py validate` computes and checks 25.
  - The selection is described as "20–50 % cloud", but the ranking puts every pinned frame at the lower bound (STAC cloud 20–24 %), so class composition is near-identical across samples. The ranking is deterministic and documented.
  - The README's "19–96 % of words ≥ 65536" is a probe figure; the realized range is 14–72 %.
