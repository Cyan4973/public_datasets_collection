# Janelia FlyEM hemibrain tissue-type classification uint8: development report

## Outcome

I accepted `janelia_hemibrain_tissue_type_mask_512nm_u8`. It collects the whole Janelia FlyEM hemibrain machine-learned tissue-type classification volume (`mask_normalized_round6`) at the published 512 nm pyramid level, one complete z-section per sample, as uint8 class codes.

The accepted `janelia_hemibrain_v12_connectome_segmentation_1um_u64` comes from the same bucket but is a different family:
- **That recipe:** the proofread v1.2 body-ID segmentation, with sparse neuron IDs up to 7.1e9 at 64 bits.
- **This recipe:** a different layer and a different quantity. It is a 7-class semantic tissue map (broken white tissue, trachea, cell bodies, dark matter, large dendrites, neuropil, out of bounds; 0 = unlabelled), and its natural width is 8 bits.

Novelty kind: `new_quantity`. The archive is already in the corpus, and 8-bit label maps already exist. What is new is a connectomics tissue-class volume.

## Source and rights

- **Bucket:** `gs://neuroglancer-janelia-flyem-hemibrain`, read anonymously over HTTPS.
- **`mask_normalized_round6/info`:** 6,436 bytes decoded, SHA-256 `78207cad…81d2`.
- **`mask_normalized_round6/segment_properties/info`:** 274 bytes, SHA-256 `e29e18ce…93f7`. This is the class dictionary, ids 1..7.
- **`mask_normalized_round6/512.0x512.0x512.0/0.shard`:** 15,861,560 bytes, MD5 `7780bf5cf032e5e03e12c0c09529f3db` (GCS md5 `d4C/XPAy5eA+EsDAlSnz2w==`), last modified 2020-01-14.
- **License:** CC BY 4.0.
  - The Janelia project page <https://www.janelia.org/project-team/flyem/hemibrain> states "Hemibrain is licensed under CC-BY" and links to CC BY 4.0.
  - The bucket README lists "Tissue type classifications — Volumetric labels (at original 16x16x16nm resolution, as well as downsamplings) gs://neuroglancer-janelia-flyem-hemibrain/mask_normalized_round6" as part of the hemibrain release.
  - This is the same grant as the accepted 64-bit hemibrain recipe.
- **Citation:** Scheffer et al., eLife 2020;9:e57443.

## Shape and conversion

**Decode (pure standard library):**
- **Container:** `neuroglancer_uint64_sharded_v1` with shard_bits 0, minishard_bits 3, preshift 9, identity hash, gzip data and gzip minishard indices.
- **Chunks:** 990 chunks of 64³ in a 9×10×11 grid, all listed, none missing.
- **Chunk encoding:** gzip'd `compressed_segmentation` (uint64, 8³ blocks). Observed encoded_bits are 0, 1, 2 and 4.
- **Edge chunks:** clipped to the volume size [538, 621, 647].

**Narrowing:** every lookup-table value a block references is asserted to be ≤ 7 before it is stored as uint8. A larger value stops the build, so the narrowing is lossless.

**Natural record:** one complete z-section, 621 rows × 538 columns, x fastest, written in native z order. Planes are not tiled and not concatenated.

**Filter:** a section is kept if at least 20% of its voxels are tissue (classes 1–6). The rule drops the boundary sections, which are mostly out of bounds (class 7), and both all-0 end sections (z=0 and z=646).

The 512 nm level is the finest level whose whole volume fits under the 1 GB cap; the 256 nm level would be about 1.7 GB.

## Accepted output

| Item | Value |
|---|---|
| Series | `hemibrain_tissue_type_512nm_u8` (primary, native_numeric, uint8) |
| Samples | 513 of 647 z-sections, contiguous z=55..567 |
| Bytes per sample | 334,098 |
| Primary values and bytes | 171,392,274 |
| Value range | 0..7 |

- **Kept class mix:**

  | Class | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 |
  |---|---|---|---|---|---|---|---|---|
  | Share of kept voxels | 0.5% | 3.0% | 4.1% | 10.4% | 4.6% | 7.1% | 29.6% | 40.7% |

- **Per-plane modal share:** deciles from 0.35 to 0.62, maximum 0.7905. Values 0 and 7 together are at most 0.7956 in any kept plane.
- **Unlabelled border:** every plane has 1,695 voxels of class 0, forming a one-voxel source border at x=0, y=0 and y=620.
- **Aggregate SHA-256:** `08fc4dc25ca79fbf77efd0a7efc32ed3557dbbb24fc3d235e74380467652b77e`
- **Strict v2:** OK.
  - Nearest family: `modis_active_fire_mask_u8`, at fdist 0.1683.
  - best_bf is 9.82 here against 144.5 for that family.
  - Transformer gap_pct is 8.1.
  - No redundant series, no sibling clones, no interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **verify.sh:** I ran it myself; it succeeded in 39 s. The independent reference decoder shares no code with the build decoder (per-minishard hash lookup, big-integer index unpacking, uint32-pair lookup tables) and matched all 513 planes byte for byte.
- **Offline build:** build.sh and verify.sh only use local files. Grep found no network calls and no credentials.
- **Spatial structure:**
  - ASCII renders of z=60, 300 and 560 show a coherent brain section: a cell-body rind around neuropil, surrounded by out-of-bounds.
  - The rate of label changes is the same at 64-voxel chunk boundaries and 8-voxel block boundaries as inside them (about 0.10–0.16). So chunk Morton ordering, block order and voxel order are all correct.
- **Near-duplicates:** adjacent planes differ in 6.5–18% of voxels.
- **Fill warning (mode_share 0.8026):** I reproduced the driver's windowed sampling. Only the last kept plane, z=567, crosses 0.80 (windowed 0.8026, whole plane 0.7905). The dominant value is the published "out of bounds" class. The other sampled planes have shares of 0.35–0.47, so the warning is justified and needs no repair.
- **Rights:** I opened the Janelia hemibrain page and the bucket README myself. They cover this exact layer.
- **Novelty:** `novelty.py --url/--terms/--type/--archive` matched only the 64-bit body-ID layer from the same archive. There are no downstream matches.
- **Documentation nit, not blocking:** the README names only z=646 as an all-0 dropped section; z=0 is all-0 as well.
