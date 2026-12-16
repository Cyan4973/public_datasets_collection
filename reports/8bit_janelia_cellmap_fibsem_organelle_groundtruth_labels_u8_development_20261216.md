# Janelia CellMap FIB-SEM organelle ground-truth uint8 development

## Outcome

Accepted `janelia_cellmap_fibsem_organelle_groundtruth_labels_u8`: 20 complete Janelia CellMap expert dense organelle ground-truth crops. They are the `labels/groundtruth/cropN/all` arrays at pyramid level `s0`, 4 nm isotropic voxels, each emitted as one native uint8 3D class-code volume in C order (z, y, x).

This is the first CellMap / COSEM / OpenOrganelle family in the corpus at any width. Its closest relatives are the existing 8-bit segmentation label maps:
- `janelia_hemibrain_tissue_type_mask_512nm_u8`: machine-classified, 7 blocky classes at 512 nm.
- `coco_panoptic_val2017_labels_u8`, `bbbc038_nuclei_masks_u8`, `msd_hippocampus_segmentation_labels_u8`, `tcia_saros_ct_body_region_labels_u8` and `gooseex_alice_lidar_point_semantic_class_u8`.

This family is different: manual 3D annotation of nested subcellular compartments at 4 nm, with thin membrane shells around lumens and 10–26 classes per crop. Strict v2 measured it OK. The nearest family is the Stardust CIDA dust TOF spectra (fdist 0.3232), not a label map. Novelty kind: new source, meaning a new archive and annotation line within the existing label-map modality.

## Source and rights

- Source: the public AWS Open Data bucket `janelia-cosem-datasets` (us-east-1), fetched with anonymous HTTPS GETs.
- Pinning:
  - Per crop: the ListObjectsV2 object count, byte total and SHA-256 of the sorted `key\tsize\tETag` listing are pinned in `scripts/crops.tsv`.
  - Per chunk: size and MD5 (the single-part S3 ETag) are checked.
- Downloaded: 4,689 zstd chunk objects (32,224,859 bytes) plus 917 small class-metadata JSON files, 20 crop/array metadata sets and 20 listings.
- License: CC BY 4.0. The AWS Open Data Registry entry (`awslabs/open-data-registry/datasets/janelia-cosem.yaml`) states `License: CC-BY-4.0` for "Raw FIB-SEM datasets and derived data" (`arn:aws:s3:::janelia-cosem-datasets`), managed by Janelia Research Campus. The registry page's schema.org metadata also reads `"license" : "CC-BY-4.0"`. The COSEM introduction document describes ground-truth volumes labelled by human annotators as part of this bucket's data.
- Citation: the registry entry; Heinrich et al., Nature 599:141 (2021); Xu et al., eLife 2017;6:e25916.
- Safety: annotations of mouse tissue and cultured-cell EM volumes. No personal data and no credentials.

## Shape and conversion

Each natural record is one complete annotated crop: the zarr v2 array `<ds>/<ds>.zarr/recon-1/labels/groundtruth/cropN/all/s0` (`|u1`, zstd, 64³ chunks, fill 0, `/` separator).

Conversion:
- Every chunk is decompressed with stdlib `compression.zstd` to 262,144 bytes.
- Its in-bounds part is placed at (64·cz, 64·cy, 64·cx).
- Edge padding is dropped and the crop is written as raw uint8, C order.

Codes are the stored source values with no remap. Code k is global CellMap class id k, i.e. position k in the canonical 66-name list; 0 means unlabeled. Only atomic classes can occur. Build and verify enforce three rules, any failure being fatal:
- The count of each code equals the matching class's `complement_counts` voxel count.
- The code-0 count equals the voxel count minus the annotated atomic counts.
- No composite or unannotated class code appears.

Selection was made from bucket metadata only and is pinned:
1. Of 355 groundtruth crop prefixes, keep the 274 with a `|u1` `all/s0` array.
2. Keep those whose s0 scale is exactly [4,4,4] nm and that have at most 64 M voxels: 84 crops from 5 volumes.
3. Require the canonical class order, all 36 core atomic classes annotated (ribo may be missing), unlabeled ≤ 5%, modal code < 80% and ≥ 5 codes. This leaves 74 eligible crops.
4. Per volume, take the highest-entropy crops: up to 8 from kidney (small crops) and 3 from each other volume.

Per-class binary arrays, other pyramid levels, EM intensities and predictions are not emitted.

## Accepted output

- Volumes:
  - jrc_mus-kidney: 8 crops, 200³ except crop141 at 300³.
  - jrc_mus-liver-zon-1, jrc_mus-liver-zon-2, jrc_sum159-4 and jrc_ut21-1413-003: 3 crops each, 400³.
- Primary samples: 20
- Primary values and bytes: 851,000,000
- Minimum sample: 8,000,000 values
- Median sample: 64,000,000 values
- Maximum sample: 64,000,000 values
- Chunks decoded: 4,689; absent: 0
- Distinct codes per crop: 10–26. The union of realized codes is {0–24, 26, 28, 30, 35, 36, 47, 48}.
- Modal-code share: 0.288–0.575 (cyto 35, nucpl 28 or mito_lum 4).
- Unlabeled share: 0 everywhere except crop214, at 0.0243.
- Zeroth-order class entropy: 2.04–2.94 bits.
- Aggregate decoded SHA-256 (samples concatenated in index order): `43871db0fbbc7cc871fd32b24ec941e799af5cf187e57a118c828f2f7ce61199`
- Strict v2: OK. best_bf 26.37 (top op `zl.range_pack`), gap_pct 34.09. Nearest family `nasa_pds_stardust_cida_dust_tof_spectra_u8` at fdist 0.3232. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **Verify:** I ran `verify.sh` myself: `verify_ok samples=20 bytes=851000000`. The verifier does not import the build module; it re-decodes every chunk byte for byte and repeats the count, quality, hash, index and manifest checks.
- **Assembly:** neighbour-voxel equality across chunk seams (index 63→64) equals the chunk-interior rate (62→63, 64→65) on all three axes in all 20 samples. There is no transposition or misplacement.
- **Code semantics:** spot-checked by hand. In jrc_sum159-4 crop209 the class list omits ribo, so cyto sits at list position 34. Yet the code-35 count (8,496,645) equals cyto `complement_counts.present`, and the code-28 count (34,655,176) equals nucpl present. In crop140, code 47 (19,506) equals perox_mem present. In crop214, code 16 (3,138,935) equals er_mem present.
- **Independence of crops:** the s0 translations in `all/.zattrs` show no spatial overlap between crops of the same volume. All 20 sha256 values are distinct, and every crop is at a [4,4,4] nm scale.
- **Rights:** I read the registry YAML and the registry page myself (CC-BY-4.0 for the bucket's raw and derived data). No credential strings are present, and the build and verify scripts contain no URLs.
- **Novelty:** `novelty.py --url` (bucket, registry and openorganelle) and `--terms` (cellmap openorganelle cosem fibsem organelle groundtruth) found no prior recipe, registry, ledger or downstream match. `--type segmentation_label_map` lists 6 families at 8 bits; the instrument and archive queries return 0.
- **Tooling note:** `novelty.py --url` currently crashes with `ValueError: Invalid IPv6 URL` on another recipe's unparseable URL `https://www.exomol.com${links[0]}`. I ran it through a `/tmp` wrapper that skips unparseable recipe URLs; the repository was not modified.
