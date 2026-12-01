# MegaScenes COLMAP SIFT descriptors uint8 development

## Outcome

Accepted `megascenes_colmap_sift_descriptors_u8`, the per-photo SIFT keypoint
descriptor matrices from the COLMAP feature databases published with
MegaScenes v1.0.

This family is distinct from the accepted `megascenes_colmap_sfm_point_xyz_f64`.
That recipe takes bundle-adjusted 3-D point coordinates and reprojection
errors from `reconstruct/*/points3D.bin`. This recipe takes the 128-D
gradient-orientation histograms, quantized to uint8, that COLMAP stored for
every detected keypoint in `databases/descriptors/*/descriptors.db.gz`. It
uses a different file class, a different quantity and a different width.
Novelty kind: `new_quantity`. No local-image-descriptor family exists locally
or downstream at any width; downstream has only learned embeddings
(`dino_embed`, `llama_q8_embed`, `glove`). Measured breadth: OK. The nearest
family is `downstream:cov_hillshade` at distance 0.0653.

## Source and rights

- Source: MegaScenes v1.0 (Cornell; Tung et al., ECCV 2024), AWS Open Data
  bucket `s3://megascenes`, read anonymously over HTTPS
- Objects: 48 `databases/descriptors/000/<sss>/descriptors.db.gz`, 301,051,159
  bytes gzip'd, each pinned in `sources.tsv` by size and MD5 (single-part ETag),
  last modified 2024-06-06
- License: CC BY 4.0. The dataset README License section says "This dataset
  is licensed under the Creative Commons Attribution 4.0 International
  License. The photos in the `images/` folder have their own licenses". The
  AWS Open Data registry entry (`megascenes.yaml`) says the same. The README
  documents `databases/descriptors/` as the Descriptors table extracted from
  each scene's COLMAP database, which is a dataset artefact rather than a
  photo.
- No photos, image names, keypoint locations or pixel data are fetched or
  emitted.

## Shape and conversion

The natural record is one photo's row of the COLMAP `descriptors` table:
`(image_id, rows, cols=128, data BLOB)`, where `data` is a row-major
`rows x 128` uint8 matrix. Each `.db.gz` is gunzipped to a temporary file,
which is deleted afterwards, and read with stdlib `sqlite3`:
`SELECT image_id, rows, cols, data FROM descriptors ORDER BY image_id`. Each
row must have `cols == 128` and `len(data) == rows*128`. The BLOB is written
byte-for-byte as one sample. Photos are never concatenated per scene.

The selection never looks at content. Of the 989 keys under
`databases/descriptors/000/`, the pool keeps those with 1 KiB < size <= 16 MiB
(521 keys; this drops 17 empty 285-byte DBs and bounds the transfer). After
sorting by key, the rule picks `pool[floor(i*521/48)]` for i = 0..47. Within
a scene, the first 8 non-empty, non-duplicate images by `image_id` are kept.
The pool limit biases the selection toward small scenes (1-17 images); the
README documents this.

## Accepted output

- Source DBs: 48 (301,051,159 bytes), holding 286 images
- Images skipped as empty: 0; byte-identical duplicates: 0; beyond the cap: 48
- Primary samples: 238 (48 scenes, 1-8 per scene)
- Keypoints: 2,333,723
- Primary values / bytes: 298,716,544
- Minimum sample: 667 keypoints (85,376 values)
- Median sample: 1,350,912 values (10,554 keypoints)
- Maximum sample: 17,375 keypoints (2,224,000 values)
- Value histogram: 4.63% zeros, 24.2% at 1-15, 23.8% at 16-31, 30.4% at 32-63,
  16.6% at 64-127, 0.25% at 128-199, none at 200-254, 29 values of 255

## Judge checks

- `gate.py`: PASS, no warnings (238 samples, median 1,347,840 values, width 8).
- I ran `verify.sh` myself: it passed. It re-derives every sample through a
  second query path (sorted IDs, then primary-key fetch) and checks sample
  sha256, the index, the stats and the manifest counts.
- Independent re-derivation with my own sqlite code: for scene 000_177 (MD5
  matches the pin), both image BLOBs are byte-identical to the emitted samples.
- I re-ran the selection rule on a fresh S3 ListObjectsV2 page (989 keys,
  pool 521, 48 picked, 301,051,159 bytes). The output is identical to the
  pinned `sources.tsv`.
- Bytes: across 73,332 rows sampled from all 238 samples, each descriptor
  row's L2 norm is 512.0 ± 1.3, and the per-sample median is 511.9 to 512.2.
  That is the signature of COLMAP's L1-root normalisation followed by
  `round(512·v)` into uint8, so the values are genuine and form one regime.
  The per-bin means show consistent 128-periodic orientation structure. The
  29 values of 255 all sit in degenerate one-hot rows (a single bin at 255,
  127 zeros), which are clamped extractor output and kept as stored.
- Duplicates: within-sample duplicate rows are at most 0.45%. Across samples,
  the only shared rows are those degenerate one-hot rows, one per pair; no
  photo is duplicated.
- Rights: I read the MegaScenes README License section and the AWS registry
  YAML myself; CC BY 4.0 covers the dataset artefacts and only the photos are
  excluded. The scripts contain no credentials.
- Novelty: `novelty.py --url/--terms/--type/--instrument/--archive/--vocabulary`
  found no descriptor family; the only same-archive recipe is the points3D f64
  family. A direct look at the downstream dirs found no SIFT or BIGANN
  material.
