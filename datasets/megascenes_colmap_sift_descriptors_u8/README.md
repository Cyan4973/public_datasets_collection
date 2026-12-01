# MegaScenes COLMAP SIFT Local Image Descriptors (uint8)

Source: MegaScenes v1.0 (Cornell; Tung et al., ECCV 2024), hosted in the AWS
Open Data bucket `s3://megascenes` (us-west-2) and read anonymously over HTTPS.

License: CC BY 4.0. The dataset README says "This dataset is licensed under
the Creative Commons Attribution 4.0 International License. The photos in the
`images/` folder have their own licenses". The datasheet and the AWS Open Data
Registry entry say the same. The descriptors are a MegaScenes artefact (the
authors' COLMAP feature extraction). The accepted
`megascenes_colmap_sfm_point_xyz_f64` was accepted on the same basis. Caveat:
the descriptors are computed from Wikimedia Commons photos that carry their own
open licenses. No photos, image names or pixels are fetched or emitted.

## Material

MegaScenes splits each scene's COLMAP database into `databases/main/.../database.db`
and `databases/descriptors/<hi>/<lo>/descriptors.db.gz`, a gzip'd SQLite
database holding only COLMAP's `descriptors` table:

```
CREATE TABLE descriptors (image_id INTEGER PRIMARY KEY NOT NULL,
  rows INTEGER NOT NULL, cols INTEGER NOT NULL, data BLOB, ...)
```

`data` is a row-major `rows x 128` uint8 matrix: one SIFT descriptor per
keypoint (4x4 cells x 8 orientation bins of gradient magnitude, normalized and
quantized to uint8 by COLMAP). Every scene was processed by the same extractor,
so this is one homogeneous regime: same dimensionality, same quantization.
Scenes differ only in photo content. A probe of scene 000/005 (5 images, 20,060
keypoints) gave values 0-184 and a zero fraction of 4.2%. Zeros and small values
are most common, and values above 150 are rare.

## Scope and selection

- Listing: `databases/descriptors/000/` (scene IDs 000000-000999), 989 keys
  in a single page, 47.0 GB in total. 17 of them are empty 285-byte DBs.
- Pool: keys with 1 KiB < size <= 16 MiB, sorted by key (521 keys). This bounds
  the transfer, since the largest objects are 0.9 GB, and drops the empty DBs.
- Pick: `pool[floor(i * 521 / 48)]` for i = 0..47. That gives 48 scenes spread
  evenly over the sorted pool (000/005 ... 000/983), 301,051,159 bytes, all
  single-part uploads (ETag == MD5). The rule is fixed and does not look at
  content. `discover.sh` documents it and `sources.tsv` pins the result.
- Per scene: images are taken in ascending `image_id`. Images with `rows == 0`
  are skipped and counted. A byte-identical copy of an already emitted matrix
  (the same photo in two scenes) is skipped and listed. The first 8 remaining
  images are emitted, so at most 384 samples. The authoring estimate was about 190 MB, but the realized output is larger (below). The rest are
  counted as `images_beyond_cap`. The cap gives breadth across scenes instead
  of depth in a few, and keeps the output near 200 MB.
- One sample per image (the natural record), never concatenated per scene.

## Realized output

From `filtered/<id>/ingest_stats.json` and the index:

- 48 source DBs (301,051,159 bytes gzip'd) hold 286 images. None has `rows == 0`
  and no byte-identical duplicates were found. 48 images fall beyond the cap
  (10 scenes have more than 8 images).
- 238 samples, 298,716,544 bytes (298.7 MB), 2,333,723 keypoints. A sample has
  between 667 and 17,375 keypoints (median 10,530), so it is 85 KB to 2.2 MB.
- Values: 4.63% zeros, 28.9% below 16, 52.7% below 32, 0.25% at 128 or above.
  The largest value is 199, except for 29 isolated values of exactly 255 in 16
  samples. They are kept as stored (probably COLMAP clamping at the uint8 limit).
- Scope bias: the pool rule (<= 16 MiB gzip'd) keeps scenes with few images,
  1 to 17 images per scene, median 5. Big scenes, with thousands of photos,
  are not represented. The per-photo descriptor regime is the same; only the
  number of photos per scene differs.
- The output is above the 150-250 MB the screener suggested, but well under
  the 1 GB limit. Every sample is a whole image, and none is truncated or
  sharded.

## Series

| series | role | content |
| --- | --- | --- |
| `sift_descriptors_u8` | primary | `rows x 128` uint8 SIFT descriptors of one photo, row-major, copied unchanged |

Index rows also carry `shape`, `image_id`, `keypoints`, `zero_count`, `min`,
`max` and `sha256`.

## Scripts

- `discover.sh`: re-lists the prefix and re-applies the selection rule, then
  diffs against `sources.tsv`. Not part of the download path.
- `download.sh`: fetches each pinned key with curl (resumable), then checks
  the size, the MD5 and a full decode: gunzip to a temp file, the SQLite magic,
  `PRAGMA quick_check`, the schema, `cols == 128` and
  `len(data) == rows*128`. The temp DB is deleted.
- `build.sh`: writes `samples/<id>/sift_descriptors_u8/<hi>_<lo>_img<image_id>.bin`,
  the index and `filtered/<id>/ingest_stats.json`. Each DB is gunzipped one at
  a time into `$DATA_DIR/tmp/<id>/` and deleted after use.
- `verify.sh`: re-derives every sample through a second query path. It lists
  the IDs, sorts them in Python and fetches each BLOB by primary key. It then
  compares sample hashes, the index, the stats and the manifest counts.
  Constant samples are fatal.
- `scripts/megascenes_descriptors.py selftest`: builds a synthetic gzip'd
  descriptors DB (rows inserted out of order, one empty image) and checks both
  query paths, the rejection of short blobs, `cols != 128` and non-SQLite
  payloads, and the cleanup of temp files.
