# Objaverse 1.0 rigged Sketchfab glTF: dominant skinning weight (float32)

This recipe collects one primary series, `skin_weight0_f32`. Each sample is
one Objaverse 1.0 object, a Sketchfab model exported to GLB by Sketchfab's glTF 2.0
converter. A sample holds component 0 of the object's `WEIGHTS_0` accessors, one
float32 value per skinned vertex. These are the linear-blend-skinning weights of
artist-authored character and creature rigs.

The Sketchfab converter writes each vertex's 4 joint influences sorted in
descending order and normalized to sum 1. Component 0 is therefore the dominant
joint weight, in [0.25, 1], and exactly 1.0 marks a vertex bound rigidly to one
joint. Build and verify check this per vertex rather than assume it.

## Realized output (build of 2026-12-19, with sample dedupe)

- 3,620 candidates. Download status: 1,613 ok, 1,850 without `WEIGHTS_0`
  (animated but unskinned), 156 with fewer than 1,000 vertices, 1 with more than 500,000.
- Build skips: 456 objects. 232 degenerate rigid rigs (exact 1.0 in at least 95% of
  vertices), 42 not normalized, 19 with weights outside [0, 1], 14 not sorted
  in descending order, 13 with fewer than 8 distinct words. The out-of-range objects
  hold a few garbage vertices in the published accessor (stride 16), such as
  `(-235628.7, 1.94, 1e-40, 0)` or `(-2.52, 207.07, 34.26, -14.53)`. They are
  excluded whole, not clipped.
- Plus 136 `duplicate_of_earlier_sample` skips in 69 groups: objects that pass every
  value rule but whose component-0 bytes are identical (same sha256) to an object
  already emitted earlier in selection order (shard, uid). These are the same rig
  uploaded several times with different animations. Skinning weights do not depend
  on the animation, so the uploads produce identical samples. The largest group is
  one character rig uploaded 25 times (first uid `6ec25cc2061b43ee89e23d816d2a7171`,
  24 duplicates). The next largest groups have 10, 7 and 6 uploads. Only the first upload is kept.
  Each skip records `duplicate_of` in `ingest_stats.json`. A few near-identical
  (not byte-identical) pairs and about 2% accessor-level overlap between different
  objects remain; they are kept.
- **1,157 samples, 31,239,564 float32 values, 124,958,256 bytes**. The median sample
  has 9,874 values (range 1,006 to 434,055).
- All 1,157 emitted objects are `by` (CC BY 4.0). The `cc0` candidates in
  these shards did not survive the filters. Generators: Sketchfab-12.x 974,
  Sketchfab-13.x 178, Sketchfab-14.x 5.
- Exact 1.0 is 39.3% of the series. Per sample it runs from 0% (5th
  percentile 6.2%, median 36.5%, 95th percentile 83.9%) to 94.9%.
- Distinct words per sample: median 2,631, min 8, max 219,957. The
  distinct/values ratio has a median of 0.32. 131 samples have at most 256 distinct
  values and 39 at most 64: those rigs were painted with round values or quantized upstream.
  Across the series there are 6,156,196 distinct words.
- Download realized 1,485,872,667 bytes: 50.6 MB of metadata, 695.0 MB of headers
  (3,620 files) and 738.6 MB of weight spans (15,404 accessors). That is more than the
  1.2 GB estimate, because the spans are 16-byte VEC4 elements, of which only
  4 bytes per vertex are emitted.
- `selection.tsv` in this recipe pins every candidate's glb size, LFS sha256 and status
  from this download.

## Source and license

- Repository: `huggingface.co/datasets/allenai/objaverse` (gated=false), pinned
  to commit `d77892b9b88fbd7967754d6f022fe8fe2bec15a9`.
- README at that commit (sha256 `6a789df9…`), which `download.sh` re-checks
  phrase by phrase: "The use of the dataset as a whole is licensed under the
  ODC-By v1.0 license. Individual objects in Objaverse are all licensed as
  creative commons distributable objects … CC-BY 4.0 - 721K objects …
  CC0 1.0 - 3.5K objects. The metadata will provide the license for each object."
- Only objects whose metadata `license` field is literally `by` (CC BY 4.0) or
  `cc0` (CC0 1.0) are used. Objects marked `by-nc`, `by-nc-sa` and `by-sa`
  are dropped. Age-restricted objects (`isAgeRestricted`) are dropped too.
- Attribution: `build.sh` writes
  `filtered/<id>/attribution.tsv` with uid, object name, author username,
  display name and profile URL, license and Sketchfab URL, for every emitted
  object. It is bookkeeping and counts toward no floor.

## Scope

- The scope is the 14 metadata shards `metadata/000-000.json.gz` … `000-013.json.gz`.
  They are pinned by size and LFS sha256 in `shards.tsv`, 50.6 MB in total, 5,000
  objects each. Shard `000-NNN` lists exactly the objects under `glbs/000-NNN/`.
- Candidates are objects with license `by` or `cc0`, `animationCount > 0` (only
  animated Sketchfab models carry rigs) and not age-restricted. The 14 pinned
  shards yield 3,620 candidates. Most uids are 32 hex characters.
  About 2 legacy objects per shard carry 26-27 character alphanumeric uids,
  2 of which are candidates. They resolve the same way (for example,
  `glbs/000-008/cs5DvxO6RCCIoc9gYUlMeOObeZT.glb`, 347,704 bytes), so the uid
  check accepts both forms, still restricted to alphanumerics.
- The author-phase probe fetched 80 candidate headers from shard 000-000. 37 had
  float32 VEC4 `WEIGHTS_0`, 34 of them with at least 1,000 skinned vertices.
  12 of those were decoded fully: sorting and normalization held in all of them
  (largest deviation of the sum from 1 was 1.3e-7). 2 of the 12 were 100% rigid
  (all 1.0). The exact-1.0 share in the rest ran from 14.5% to 72.7%. The
  author-phase expectation was about 1,500 objects, about 30 M values and about 120 MB. The realized
  figures are above.

## Acquisition (span-only, `download.sh`)

Whole glbs (median about 4 MB, with geometry and textures) are never fetched.
For each candidate, `scripts/fetch_model.sh` runs these steps (`OBJ_JOBS=4` in parallel):

1. One HF `resolve` HEAD request. It returns `x-linked-size`,
   `x-linked-etag` (the LFS sha256 of the whole glb) and a signed CDN URL.
   The resolver allows 3,000 requests per 300 s per IP, so the recipe uses it
   once per object. A 429 backs off (20 s × attempt) and retries.
   Each object sleeps 0.2 s after resolving.
2. A range GET of the GLB header from the CDN: the first 64 KiB, then the rest of the JSON
   chunk if it is longer (seen up to 5.6 MB). The file is kept truncated to
   exactly 12 + 8 + JSON + 8 bytes (through the BIN chunk header). Every range
   response must be HTTP 206 with the exact `Content-Range` against
   `x-linked-size`. The GLB's declared length must equal it too.
3. `scripts/plan_spans.py` / `glbskin.plan` decide eligibility from the JSON
   (rules below). For an eligible object, one range GET per distinct `WEIGHTS_0`
   accessor fetches exactly
   `[28 + jsonLength + bufferView.byteOffset + accessor.byteOffset, + (count-1)·stride + 16)`.
   Here stride is `bufferView.byteStride` or 16. The CDN refuses multi-range
   requests (416), hence one request per accessor. A 403 (expired signature)
   re-resolves.
4. `status/<uid>.tsv` is written last. Re-runs skip finished objects and
   re-validate partial ones.

At the end, `download.sh` re-plans every object from its stored header and checks
every span size. It fails if more than 1% of candidates are 404 or malformed. It
writes `downloads/<id>/selection.tsv` (shard, uid, glb size, LFS sha256, status,
vertices, accessors). After the first successful download that file is copied
into the recipe as the pin. From then on, `fetch_model.sh` refuses a glb whose size or
sha256 changed, and `download.sh` and `verify.sh` require the realized selection to
equal the pin.

The author-phase download estimate was about 1.2 GB (realized 1.49 GB, see above): about 590 MB of headers (mean about 155 KB, the
skinned rigs carry large animation-accessor tables), about 520 MB of weight spans
and 51 MB of metadata. The expected run time is 40-90 min.

## Exclusion rules

Objects are always excluded whole. Nothing is re-sorted, re-normalized,
clipped or imputed. Header rules are applied at download time and re-derived
in `verify.py`:

- no `WEIGHTS_0` attribute (unskinned animation)
- `KHR_draco_mesh_compression`, `EXT_meshopt_compression`,
  `KHR_meshopt_compression` or `KHR_mesh_quantization` in `extensionsUsed` or
  `extensionsRequired`, or any primitive-level extension
- `WEIGHTS_1` present (more than 4 influences, so `WEIGHTS_0` would not sum to 1)
- any `WEIGHTS_0` accessor that is not componentType 5126 `VEC4`, is
  `normalized`, is sparse or view-less, sits in a non-BIN buffer, or overruns its
  bufferView or the BIN chunk
- fewer than 1,000 or more than 500,000 distinct-accessor `WEIGHTS_0` vertices

Value rules are applied in `build.py` and re-derived in `verify.py`:

- any weight non-finite or outside [0, 1]
- any vertex with w0 < max(w1, w2, w3). This keeps the "exporter-sorted" claim true.
- any vertex with |w0+w1+w2+w3 − 1| > 1e-5
- degenerate rigid rig: exactly 1.0 in at least 95% of the object's vertices
- fewer than 8 distinct component-0 words

Counts per rule, and the per-object stats of each excluded object (one-share,
distinct values, largest sum deviation), are in `filtered/<id>/ingest_stats.json`.

## Conversion

Primitives are walked in `meshes[*].primitives[*]` order. An accessor shared by
several primitives is emitted once, at first use. For each vertex i, bytes
`[i·stride, i·stride + 4)` of the fetched span are copied unchanged, giving
IEEE-754 binary32 little-endian. All accessors of an object are concatenated
into one sample, `samples/<id>/skin_weight0_f32/<shard>_<uid>.bin`. Index
min/max come from the stored float32.

Components 1-3 are not emitted. They are the 2nd to 4th largest
influences, a dependent sibling group: they sum to 1 − w0, each is at most w0,
and all three are exactly 0 on every rigidly bound vertex. Emitting them would add
zero-heavy sibling streams rather than a second independent quantity. `JOINTS_0`
(joint indices), positions and animation data are not emitted either.

## Known properties to watch

- Exact 1.0 is common, 14-73% of vertices per non-rigid probe object, so the
  series-level fill is watched. `verify.sh` fails if exact 1.0 reaches 80% of
  the series.
- Distinct values can be few relative to vertex count. One probe object had
  1,569 vertices and only 8 distinct weights (artist-painted round values);
  others had 476 distinct in 2,825. Some rigs were evidently painted or
  quantized upstream. They are kept as published, and the per-sample
  `distinct_values` is recorded in the index.

## Verification (`verify.sh`)

`scripts/verify.py` imports neither `glbskin.py` nor `build.py`. It checks:

- the metadata checksums
- that the candidate set re-derived from the metadata equals the selection
- every object status, recomputed from its header with its own walker
- every emitted sample, rebuilt vertex by vertex and compared by bytes and SHA-256
- the build skip set, which must equal the rules recomputed on their own
- index fields and min/max, at least 1,000 values per sample, no constant or under-8-distinct sample
- the attribution table, which must list exactly the emitted uids
- the floors, the 1 GB cap and the series exact-1.0 share below 0.80
- manifest `sample_count` and `total_size_bytes`

## Run

```bash
bash staging/objaverse_sketchfab_gltf_skin_weight0_f32/download.sh   # ~1.49 GB realized, resumable
bash staging/objaverse_sketchfab_gltf_skin_weight0_f32/build.sh
bash staging/objaverse_sketchfab_gltf_skin_weight0_f32/verify.sh
```
