# FIVES colour fundus photographs, green channel (uint8)

Green colour plane of the 199 distinct colour retinal fundus photographs
in the official 200-row test split of **FIVES** (Fundus Image Dataset for AI-based Vessel
Segmentation). One raw `uint8` 2048x2048 plane per photograph (4,194,304
bytes), row-major, top row first. The top-left 112x64 box, which carries a
burned-in camera-text fragment (apparently of the patient name), is blanked
to the aperture background (see "Burned-in camera text").

- Camera: Topcon TRC-NW8 tabletop fundus camera, 50° field of view,
  macula-centred, Ophthalmology Centre of the Second Affiliated Hospital of
  Zhejiang University, 2016-2021. Per the paper: "saved in PNG format with a
  resolution of 2048 × 2048 pixels. No image compression was conducted."
- Split: the publisher's fixed test split, 200 images, balanced by design
  across AMD (`_A`), diabetic retinopathy (`_D`), glaucoma (`_G`) and normal
  (`_N`). The realized counts per group are written to
  `filtered/<id>/ingest_stats.json`.
- Selection rule: every row of `data/test-00000-of-00001.parquet`, in stored
  row order, except one pinned upstream duplicate (below). Sample files are
  `row<NNN>_<image_id>.bin` (e.g. `row000_test_100_D.bin`), `<NNN>` being the
  source row. The 600-image
  train split is not taken: all 800 images would be about 3.36 GB of green
  planes, above the 1 GB cap.

## Source and licence

- Licence of record: the figshare deposit
  doi:[10.6084/m9.figshare.19688169.v1](https://doi.org/10.6084/m9.figshare.19688169.v1),
  whose DataCite record
  (<https://api.datacite.org/dois/10.6084/m9.figshare.19688169.v1>) lists
  `rights: Creative Commons Attribution 4.0 International`,
  `rightsIdentifier: cc-by-4.0`.
- Retrieved from: the Hugging Face mirror
  [`tyluan/FIVES`](https://huggingface.co/datasets/tyluan/FIVES), pinned at
  revision `78b64b74f6ed9baa533fcacbbe99bb7dcd41d517`. Its card declares
  `license: cc-by-4.0` and cites the figshare article and the paper. It is a
  repack of the original PNGs into parquet (HF `Image` feature: the PNG file
  bytes are stored per row, next to the vessel mask and an `image_id`).
  figshare answers 403 through this environment's proxy, so the mirror is the
  reachable copy. The pinned file's SHA-256 equals the git-lfs oid listed by
  the HF tree API.
- Citation (CC BY 4.0 attribution): Jin K, Huang X, Zhou J, Li Y, Yan Y,
  Sun Y, Zhang Q, Wang Y, Ye J. *FIVES: A Fundus Image Dataset for Artificial
  Intelligence based Vessel Segmentation.* Scientific Data 9, 475 (2022),
  doi:10.1038/s41597-022-01564-3. Data: figshare,
  doi:10.6084/m9.figshare.19688169.v1.

## How the resource was resolved

- `GET https://huggingface.co/api/datasets/tyluan/FIVES/tree/<rev>/data`:
  test parquet 427,415,248 bytes, lfs oid
  `6d2cfff93b642b0cf2baa79e5bdd048e32277540a27633b6191de6dd989dba4f`.
- `HEAD` of the resolve URL: 302 to a signed `us.aws.cdn.hf.co` xet URL,
  `x-linked-size: 427415248`, `x-linked-etag` = the same SHA-256.
- Footer (last 64 KB): `parquet-cpp-arrow version 25.0.1`, 200 rows, row
  groups 46/46/46/46/16; `image.bytes` chunks UNCOMPRESSED / PLAIN with RLE
  definition levels (max_def 2), DATA_PAGE v1 pages (195 pages for the 200
  values: content-defined chunking puts two PNGs in a few pages); `image_id` SNAPPY
  dictionary-encoded.
- Range probes of three row-group starts (3 x 9 MB) decoded 12 PNGs: all
  2048x2048, depth 8, colour type 2, non-interlaced, 17-41 IDAT chunks, rows
  mostly Paeth-filtered. Green plane: zero fraction 1.4-23 %, 196-256
  distinct values, zlib-9 ratio 2.7-7.9.
- Early Strict v2 gate (`zlsim.py gate`) on those 12 planes: verdict OK,
  nearest family `mpc_sentinel3_olci_lfr_iwv_water_vapour_u8` at fdist 0.249
  (not a clone); `cassini_issna` 0.267, `zenodo_hc18_fetal_head_ultrasound`
  0.282. Not a clone of the chest X-ray, mammography or hillshade families.
- Strict v2 gate on the full 199-sample build before the redaction repair:
  verdict OK; nearest `mpc_sentinel3_olci_lfr_iwv` fdist 0.254.
- Strict v2 gate on the redacted 199-sample build (current output): verdict
  OK, no redundant series, no sibling clones, no fill or interleave
  warnings; own compressor ratio 4.63 (top op `zl.delta_int`); nearest
  `cassini_issna` fdist 0.357 (gap 13.2 %),
  `zenodo_hc18_fetal_head_ultrasound` 0.378, `mpc_sentinel3_olci_lfr_iwv`
  0.387 (gap 0.2 %), none flagged as a clone.

## Output

- Series `fives_test_fundus_green_u8`: 199 samples, 834,666,496 bytes,
  `uint8`, shape `[2048, 2048]`, axes `[image_row_y, image_column_x]`.
- Index `index/<id>/samples.jsonl`: required fields plus source row and row
  group, `image_id`, diagnosis group, source PNG size and SHA-256, PNG filter
  row counts, sample SHA-256, min/max/distinct/zero/modal/mean statistics
  computed from the stored bytes.

- Realized: every PNG decoded as 2048x2048 depth 8 colour type 2 with no
  ancillary chunks; scanline filters Paeth 395,511 / Sub 9,126 / Up 2,915 rows.
  After the overlay redaction (below): per-frame exact-zero fraction
  0.16-23.6 % (mean 9.8 %), at least 60 distinct values per frame (next
  lowest 82), modal fraction at most 23.6 %; diagnosis groups
  AMD 49, diabetic retinopathy 50, glaucoma 50, normal 50. Aggregate SHA-256
  (`name<TAB>sha256` lines) is pinned in the manifest.

## Burned-in camera text (redacted)

The source frames are not fully de-identified. 174 of the 199 source frames
carry a burned-in fragment of the fundus camera's Chinese text overlay in the
top-left corner, within rows 0-105 and columns 0-52. It is the trailing,
crop-truncated character, apparently of the patient-name field: the glyphs
read as given-name characters, and the same glyph repeats in adjacent rows (a
patient's two eyes). No other corner has an overlay. Before this repair the
README and manifest claimed that no patient metadata exists in the source.
That claim was false and has been removed.

The recipe blanks a fixed 112x64 box (rows 0-111, columns 0-63; 7,168 of
4,194,304 pixels) in every frame to that frame's own aperture background, as
documented de-identification of a non-image annotation. It is not a remap of
the measured quantity: the box lies in the dark aperture surround and every
retinal-field pixel is stored unchanged.

- Guard (fatal in build and verify): every pixel of rows 112-175 x cols 0-63
  and of rows 0-111 x cols 56-63 must be <= 8, which proves that neither the
  retinal field nor a glyph reaches the box edge. The realized maximum is 4.
- Fill: the modal value of rows 112-175 x cols 0-63, smaller value on ties,
  fatal if > 4. Realized: 0 in 158 frames, 1 in 41.
- Every box pixel is set to the fill value in all 199 frames, with the same
  rule whether or not a glyph is present.
- Index fields: `overlay_box = [0, 112, 0, 64]` (y0, y1, x0, x1),
  `overlay_fill_value` and `overlay_redacted_pixels` (box pixels whose value
  changed). Realized: 604,711 changed pixels in total, 0-6,754 per frame
  (median 3,256), 12 frames with no change. The totals are in
  `ingest_stats.json`.
- All statistics are computed from the redacted bytes. The glyph had supplied
  the value 255 in 198 of the frames, and many anti-aliased levels. After
  redaction the darkest genuine photograph, `test_113_G` (mean 10.8, 81 %
  non-zero), keeps 60 distinct values. The degeneracy floor was therefore
  lowered from 64 to 32 distinct values. That frame's histogram is smooth
  over 0-59, with visible vessel and disc structure.
- Implementations: `fives_build.redact_overlay` uses row slices.
  `fives_verify.ref_redact` is a separate per-pixel implementation with its
  own literals, which are cross-checked against `fives_common`. verify
  byte-compares each stored sample against its own decode plus redaction and
  asserts that the stored box is uniformly `overlay_fill_value`.

`contains_sensitive_data = true` is kept. `contains_personal_data = false`
holds only because of this redaction. The upstream PNGs themselves still
carry the name-field fragments.

## Upstream duplicate (dropped)

In the test split, the image PNG of `test_48_A` (source row 142) is
byte-identical to that of `test_32_A` (sha256
`b0ccc9bc7f7e4f8db6ad4c3288dea7acbf6954a566578ff0bea1907db7614d46`); only
their vessel masks differ. This is a defect of the dataset itself (the
parquet repacks the publisher's files). The later row, `test_48_A`, is
dropped. The pair is pinned in `scripts/fives_common.py`. Build and verify
both check that the two PNGs are still byte-identical with that hash, and any
other duplicate image, plane or image_id is still fatal. The AMD group
therefore has 49 samples.

## Why only the green plane

The three colour planes are sibling components of one photograph on the same
grid. Green is the conventional single channel for retinal vessel analysis
(highest vessel contrast, true-zero aperture surround). Red and blue are not
emitted, to keep one homogeneous scalar component and avoid sibling clones.

## Scripts

- `download.sh`: curl, resumable (`-C -`, stall-based abort, no max-time),
  pinned size and SHA-256, then `fives_build.py check-download` (schema,
  row-group layout, codecs, first PNG IHDR).
- `build.sh`: `scripts/selftest.py`, then `scripts/fives_build.py build`
  (pure-stdlib parquet reader `fives_pq.py`, strict PNG decoder
  `fives_png.py`, parallel decode over up to 32 processes).
- `verify.sh`: `scripts/selftest.py`, then `scripts/fives_verify.py`
  (independent PNG location by signature walk + PLAIN length prefix,
  independent reference unfilter, byte comparison of every sample, full index
  and manifest recount).
- Degenerate-plane policy (build and verify): constant, fewer than 32
  distinct values, modal value above 60 %, or under 40 % non-zero pixels is
  fatal. (A fixed 15-30 % zero-fraction window was considered and rejected:
  probed frames range from 1.4 % to 23 % exact zeros because the aperture
  surround is not always exactly 0.)
