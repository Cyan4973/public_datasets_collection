# OpenNeuro ds000221 Siemens GRE field-map phase-difference int16: development

## Outcome

Accepted `openneuro_ds000221_siemens_gre_fieldmap_phasediff_i16`. The recipe collects every usable B0 field-map phase-difference volume in the MPI-Leipzig Mind-Brain-Body study (OpenNeuro ds000221, CC0). These are BIDS `sub-*/ses-*/fmap/*_acq-GEfmap_run-*_phasediff.nii.gz` images from one Siemens Verio 3T dual-echo GRE protocol (TE 5.19 / 7.65 ms). Each one is emitted unchanged as its native stored 12-bit wrapped-phase int16 codes.

This is the corpus's first MR **phase** family. The existing MRI families (`openneuro_ds000030_fmri_bold_i16`, `openneuro_ds000030_t1w_mri_f32`, `tcia_prostatex_dwi_adc_map_u16` and others) are magnitude or derived maps. So the novelty is `new_quantity`, not `new_modality` as the card claimed. Strict v2 measured the family as OK. The nearest family is `tr_ood:ign_lidarhd_intensity_u16` at fdist 0.209 (d_bf 2.45%, c_top3 5.5%, gap -1.97% vs -0.38%), so it is not a clone. No redundant, sibling, fill or interleave flags were raised.

## Source and rights

- Source: anonymous public S3 bucket `openneuro.org`, prefix `ds000221/` (objects LastModified 2024-10-18), dataset DOI 10.18112/openneuro.ds000221.v1.0.0.
- License: CC0. The BIDS `dataset_description.json` declares `"License": "CC0"` at dataset level, so it covers all files. `download.sh` re-checks the license string, the DOI and the dataset name on every run.
- Citation: Babayan et al. (2019), *Scientific Data* 6:180308.
- Safety: deidentified research MRI. Phase field maps at 2.3 mm carry no facial surface. No participant tables or demographics are retained.

## Shape and conversion

- Discovery: a paginated ListObjectsV2 of `ds000221/sub-` (14,710 keys) gives 620 phasediff keys over 317 subjects, all `acq-GEfmap`.
- Two runs are excluded with evidence in `excluded.tsv`:
  - sub-010138 ses-02 run-01, a mislabeled magnitude image (ImageType M/NORM, slope 1);
  - sub-010283 ses-01 run-01, with PhaseEncodingDirection `j` instead of `i-`.
- The 618 selected runs and their sidecars are pinned by key, size and MD5 (single-part ETag).
- Every volume must pass these checks; any deviation fails the recipe:
  - NIfTI-1 single file, `sizeof_hdr` 348 (byte order detected from it), magic `n+1`;
  - dim 3x88x88x64, datatype 4 / bitpix 16, vox_offset 352, no extension;
  - `scl_slope` 2, `scl_inter` -4096, pixdim 2.2955x2.2955x2.3 mm;
  - exactly 991,232 voxel bytes, codes within 0..4094.
- Every sidecar must state Siemens/Verio, 3 T, the two echo times, PE `i-` and ImageType `P`.
- Conversion: gunzip, then copy the voxel bytes in NIfTI order (i fastest) as little-endian int16. There is no scaling, masking, reordering or resampling. Slope and intercept go into the index as metadata.
- Duplicates: payloads with identical sha256 are emitted once. One upstream curation duplicate was found and recorded in `filtered/<id>/ingest_stats.json`: sub-010169 ses-01 run-01 is byte-identical to sub-010019 ses-01 run-01.

## Accepted output

- Listed phasediff runs: 620 (317 subjects)
- Excluded with evidence: 2
- Selected and downloaded: 618 (488,210,637 volume bytes and 460,927 sidecar bytes)
- Byte-identical duplicates skipped: 1
- Primary samples: 617 (315 subjects; 226 ses-01 and 391 ses-02)
- Values per sample: 495,616 (88x88x64), the same for every sample
- Primary values: 305,795,072
- Primary bytes: 611,590,144
- Global stored range: 0..4094, all 4,095 codes present
- Aggregate SHA-256 of the samples concatenated in index order: `6e0407eeb34aa325c10acfb7ea0529e123504682b14ba1fca3b644a68f2be08c`
- Strict v2: best_bf 1.457 (top op `zl.delta_int`), gap_pct -1.97%, mode share 2.5%, verdict OK

## Judge checks

- `gate.py`: PASS with no warnings (617 samples, median 495,616 values, width 16).
- `verify.sh`: I re-ran it and it passed in 29 s. It independently re-parses every source volume and compares it byte-for-byte with the emitted sample. It also checks source MD5, sha256, stored min/max, non-degeneracy, duplicate bookkeeping and manifest totals. `build.sh` and the scripts make no network calls.
- Bytes: I read 10 samples spread across the index with stdlib `array`.
  - Every one has range 0..4094, 4,095 distinct codes, entropy 11.1-11.4 bits and mean about 2,000.
  - Lines through the head are smooth near code 2000 with wrap jumps; corner lines are uniform noise.
  - About 55-60% of voxels are background noise, matching the README.
  - The i=0 plane is constant at 2048 (zero phase) in the source, which explains the 2.4-2.5% mode.
  - Width is honest: native Siemens 12-bit phase in a NIfTI int16 container.
- Near-duplicates: across all 617 samples, a sha1 per slice (64 per volume) and per high-entropy row (3 slices x 88 rows) found no shared slice or row.
- Homogeneity: I tabulated all 618 sidecars. Siemens Verio, 3 T, TE1 0.00519 s, TE2 0.00765 s, TR 0.68 s, flip 60, PE `i-` and ImageType ORIGINAL/PRIMARY/P/ND each appear 618/618.
- Rights: I read `dataset_description.json` both locally and live from S3 (`"License": "CC0"`, DOI matches). The bucket is anonymous and not requester-pays. I found no credentials in any script.
- Novelty: `novelty.py` with the URL and with the terms phasediff/fieldmap/GEfmap/"field map"/Mind-Brain-Body found nothing in recipes, registry or downstream apart from this candidate. The measurement type and instrument line have 0 members. Novelty is relabelled from `new_modality` to `new_quantity`, because MRI magnitude volumes already exist at 16 bits.
- Nit (not blocking): `discover.sh` documents the selection derivation, but its output columns (`etag`, column order) differ slightly from the committed `selection.tsv` (`md5`, which equals the single-part ETag). The selection itself is pinned and verified.
