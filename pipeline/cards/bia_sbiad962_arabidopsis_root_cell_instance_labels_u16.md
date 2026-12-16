# BioImage Archive S-BIAD962 (CC0): Proofread 3D Cell Instance-Segmentation Label Volumes of Whole Arabidopsis Roots (FLC-Venus lines Ler/fca1/fca3, companion to S-BIAD425), ImageJ Hyperstacks 1024x512xZ, Native UInt16 Cell IDs

- Candidate id: `bia_sbiad962_arabidopsis_root_cell_instance_labels_u16`
- Width: uint16
- Quantity: Per-voxel cell instance ID (0 = background, 1..~2050 = individual segmented root cells) in dense 3D confocal-derived segmentations of whole Arabidopsis root tips
- Source: https://www.ebi.ac.uk/biostudies/BioImages/studies/S-BIAD962
- Resources: https://www.ebi.ac.uk/biostudies/api/v1/files/S-BIAD962?length=50&start=0, https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/962/S-BIAD962/Files/S-BIAD425/segmentations/Venus_rep2/corrected_segmentations/LerFLCvenus_root1.tif, https://ftp.ebi.ac.uk/biostudies/fire/S-BIAD/962/S-BIAD962/Files/S-BIAD425/segmentations/Venus_rep1/corrected_segmentations/fca3_FLCVenus_root1.tif
- License: CC0
- License evidence: https://www.ebi.ac.uk/biostudies/api/v1/studies/S-BIAD962
- License quote: Title : Segmentation masks for arabidopsis root cells from the study S-BIAD425 ... Description : Instance segmentation masks for individual arabidopsis roots ... License : CC0
- Natural record: One whole-root 3D label volume (one corrected_segmentations/*.tif ImageJ hyperstack, 1024x512 x 70-110 Z slices, uncompressed little-endian uint16 strips)
- Estimated samples: 10
- Estimated primary values: 470,000,000
- Estimated download bytes: 950,000,000
- Estimated primary bytes: 940,000,000
- Decode path: Stdlib TIFF IFD parse (struct): first IFD gives 1024x512, BitsPerSample=16, Compression=1, one strip per slice of 1,048,576 bytes; ImageJ description 'images=N slices=N'; pixel data is contiguous from StripOffsets[0] (368-400) for N slices -> read N*1,048,576 bytes as '<H'. Verify file size = offset + N*1MiB + trailing IFDs. No decompression needed.
- Novelty kind: new_content_same_modality
- Measurement type: segmentation_label_map
- Instrument line: plant_root_confocal_cell_instance_segmentation
- Archive collection: ebi_bioimage_archive
- Novelty evidence: novelty.py --url/--terms: no match for S-BIAD962/S-BIAD425/arabidopsis; not in attempts/dataset_status.tsv or pipeline/candidates.tsv. The only 16-bit segmentation family is zenodo_vacv_core_segmentation_mrc_u16 / downstream vacv_core_segmentation_volume_u16, which is a binary 0/255 sparse mask (manifest: 'exactly two labels 0/255'). This is a dense multi-thousand-ID instance map: probe slices have 200-670 distinct IDs per slice, max ID ~2000-2040, background 15-64% per slice (cells tile the root), zlib 20-36x. Other segmentation_label_map families are u8 (bbbc038, msd, gooseex) or u32 (coco panoptic). Piecewise-constant runs with large ID jumps at cell walls are a regime the 16-bit corpus lacks.
- Homogeneity: One deposition, one pipeline (segmentation plus manual correction of the same confocal root stacks), identical 1024x512 grid and uint16 ID semantics in every file. Only Z depth varies (70-110 slices). Take whole volumes only, no tiling. Suggest a deterministic sorted subset of ~10 roots across Venus_rep1/rep2 and the Ler/fca1/fca3 genotypes under ~950 MB (all 37 roots total 3.33 GB, over the 1 GB cap).
- Risks: (1) Instance IDs could draw the 'opaque ID' proxy objection. Precedent: accepted segmentation families (vacv u16, bbbc038 u8, coco panoptic u32) treat curated label maps as primary, and S-BIAD962 is a standalone annotation deposition, not a QA mask attached to imagery. (2) Only ~10 natural samples fit under the 1 GB cap because volumes are ~90 MB; the source offers 37. (3) ftp.ebi.ac.uk was intermittently refused through the proxy (503 connection_refused, then 206 OK on retry), so download.sh needs curl --retry --retry-all-errors. (4) A few slices sampled at 64% background; whole-volume fill is estimated ~35-55%, well under 80%, but measured on only 2 roots.
- Probe evidence: BioStudies files API: 37 files, 3,330,861,538 bytes total, 57.7-115.4 MB each. Range GET 0-65535 on LerFLCvenus_root1.tif -> 206: II*, IFD 256=1024 257=512 258=16 259=1 273=368 279=1048576, ImageJ 'images=87 slices=87'. Slice 43 (1 MiB range): 396 distinct, max 2001, 64% zeros, 24,986 value changes in 524,288 px, zlib 36.5x. Central rows of slices 5-82: 15-33% zeros. fca3_FLCVenus_root1.tif: 110 slices, slices 3/20/90: 26-36% zeros, 200-668 distinct, max 1948-2038, zlib 19.6-33.8x. Adjacent slices 20/21 differ in 9% of voxels (genuine 3D).

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_020928_413323.jsonl`).
