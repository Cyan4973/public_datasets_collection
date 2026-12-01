# ABC CAD Dataset chunk 0032: STEP B-rep CARTESIAN_POINT coordinates (float64)

Boundary-representation CAD geometry at native double precision. ABC
("A Big CAD Model Dataset For Geometric Deep Learning", Koch et al., CVPR 2019)
is a set of one million Onshape public-document CAD models. They are
distributed in 100 chunks of 10,000 models on the NYU Faculty Digital Archive.
This recipe takes the STEP AP214 archive of chunk 0032. For each model it
emits every `CARTESIAN_POINT` coordinate as one interleaved x, y, z
little-endian float64 array.

## Source and rights

- Item record: <https://archive.nyu.edu/handle/2451/44349> (hdl:2451/44349),
  "ABC Dataset Chunk 0032".
- Archive: `abc_0032_step_v00.7z`, 981,130,031 bytes,
  SHA-256 `fad11429a20048a19742b7d0bd040a7121c9b1bc28cd70122768c6f1c03962d2`.
  The MD5 `12e4eb54b8a0b64af9bf725b37076ae8` matches the ABC project's own
  list, <https://deep-geometry.github.io/abc-dataset/data/md5.yml>.
- License: the item record's **Rights** field reads `MIT License`, and its
  description says "The dataset is released under the MIT License."
- Creator copyright caveat: the same record says "The copyright of these CAD
  models is owned by their creators. For licensing details, see Onshape Terms
  of Use 1.g.ii." That clause (<https://www.onshape.com/legal/terms-of-use>,
  "Your Content") covers Public Documents of free-plan users created on or
  after 2018-08-07, and earlier public documents without a LICENSE tab. For
  these, the owner grants "a worldwide, royalty-free and non-exclusive license
  to any End User or third party accessing the Public Document to use the
  intellectual property ... without restriction, including without limitation
  the rights to use, copy, modify, merge, publish, distribute, sublicense,
  and/or sell copies". Public documents created before that date with a
  LICENSE tab reserving more rights keep those rights. The ABC release does
  not flag such documents individually. All 2,950 STEP headers in the
  consumed range carry June 2018 timestamps. That is the export date, not the
  document creation date, so it does not settle which branch of 1.g.ii
  applies to each model. Residual risk: a judge relying only on the MIT
  release statement accepts the dataset's own licensing.
- `download.sh` refetches the item record and fails unless the MIT text is
  present.

## What is collected

- **Natural record**: one STEP model file
  (`<8-digit id>/<id>_<onshape doc hash>_step_<part>.step`).
- **Sample**: all `CARTESIAN_POINT` entities of that model, in file (entity)
  order, as `x0 y0 z0 x1 y1 z1 ...` float64 LE. One `.bin` per model.
- **Quantity**: 3-D positions in metres. They include B-rep vertices, placement
  origins of analytic surfaces and curves, line anchors, and B-spline
  curve/surface control points. Values mix exact design constants (0.0508 =
  2 in, 0.0381, 0.0254) with computed intersection, fillet and spline values
  at 15 significant digits. Some user models sit far from the origin, so the
  range reaches about ±5,000 m, Onshape's modelling-space bound.
- **Not collected**: `DIRECTION` unit vectors, `VECTOR` magnitudes, radii,
  knot vectors, rational weights. These are different quantities and units.

## Population rule (deterministic)

Models are processed in archive order (00320000 → 00329999). A model is kept
whole when all of the following hold:

1. it is an ISO-10303-21 file with a DATA section;
2. every `LENGTH_UNIT` is metre: either `SI_UNIT($,.METRE.)`, or Onshape's
   `CONVERSION_BASED_UNIT('METRE', #k)` where `#k` is
   `LENGTH_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.0), <SI METRE>)`;
3. every `CARTESIAN_POINT` is a simple instance with exactly three REAL
   coordinates. A model containing a 2-D point (parameter-space pcurve) or a
   malformed token would be skipped as a whole;
4. it has at least 1,000 coordinate values. This population filter follows
   the repository's median floor; models are never concatenated or split;
5. its float64 bytes are not an exact duplicate (SHA-256) of an earlier kept
   model.

Collection stops at the first eligible model that would push the total past
200,000,000 bytes. Downstream sub-samples about 100 MB per family, so this is
deliberately below the 1 GB cap.

A full-archive survey before writing the recipe (all 10,000 models) found:
all 46.9M points are 3-D; all 10,000 files use the same Onshape metre unit
chain; no `CARTESIAN_POINT` spans lines; 3,818 models have ≥1,000 values;
14 duplicate groups hold 48 redundant models in total (only one of them among
≥1,000-value models, and it falls after the cap). Three models of
13.9M values each (540 MB STEP files, archive positions 5097/5101/5144) fall
after the cap.

## Realized output

| | |
|---|---|
| samples (models) | 988 |
| primary bytes | 199,492,032 |
| values | 24,936,504 (8,312,168 points) |
| median values / model | 4,977 |
| smallest / largest model | 1,008 / 2,702,925 values |
| archive members consumed | first 2,950 (1,962 below 1,000 values) |
| cap reached at | `00322950/00322950_a980a423e178fd5d3e650946_step_012.step` |
| distinct Onshape documents | 554 |
| float32-exact values | 2.9% |
| worst single-value share in a model | 41.6% (0.0; parts sitting on a datum plane) |

Exact repeats are part of the material. The largest model opens with 10,000
`(0, 0, 0)` placement origins, yet holds 1,016,810 distinct values overall.
`verify.sh` fails a sample with fewer than 4 distinct values or with one value
above 90%.

The largest model holds 21.6 MB, about 11% of the bytes. The five largest
together hold 21%. Several models share an Onshape document hash (different
parts of the same document, `_step_000`, `_step_001`, ...). They are different
solids and are kept. Exact duplicates are removed; near-duplicates are not.

## Decode path

The 7z is a solid LZMA archive that expands to 8.57 GB, which is too large to
extract under the per-candidate disk cap. `build.sh` never extracts it:
`bsdtar -cf - --format pax @abc_0032_step_v00.7z` (libarchive, the system
`/usr/bin/bsdtar`) re-serializes the members as a tar stream on stdout.
Python's `tarfile` reads it in streaming mode (`r|`), in one sequential pass.
Parsing is pure standard-library Python (`scripts/abc_step_build.py`). It
joins lines, matches `#n = CARTESIAN_POINT('name', (x, y, z));` with a regex,
requires the match count to equal the count of `CARTESIAN_POINT` tokens, and
converts with `float()`. `verify.sh` (`scripts/abc_step_verify.py`) re-streams
the archive and uses a quote-aware statement tokenizer, an entity table for the
unit chain, and `Decimal` conversion. It re-applies the population rule and
requires byte-identical samples, matching index rows, min/max from the stored
doubles, non-constant samples, and manifest totals.

Both parsers were self-tested on synthetic Part 21 inputs: a metre conversion
unit, plain SI metre, millimetre and inch units (rejected), a factor other
than 1 (rejected), a 2-D point (rejected), a malformed REAL (rejected), a
multi-line entity, a name string containing `;` and `''`, and `0.`, `-0.` and
`E-18` reals.

## Scripts

- `download.sh`: fetches the item record and the ABC `md5.yml` and checks
  them. It then runs one full GET of the archive into `.part` (no resume: the
  server ignores Range) with `--speed-limit 1024 --speed-time 180`, and up to
  6 attempts that each restart from byte 0. The file is renamed only after
  size, 7z magic, SHA-256 and MD5 match, and the member listing must hold
  exactly 10,000 STEP files.
- `build.sh`: streams and parses the archive and writes
  `samples/<id>/abc_0032_step_cartesian_point_xyz_f64/*.bin`,
  `index/<id>/samples.jsonl` (with `abc_model_id`, `onshape_document_hash`,
  `source_member`, `source_member_index`, `sha256`, `min`, `max`) and
  `filtered/<id>/ingest_stats.json`. It takes about 3 minutes.
- `verify.sh`: re-derives everything independently. It takes a few minutes.

Requires `bsdtar` (libarchive 3.x with liblzma) and Python 3.11+ (uses
`tomllib` and possessive regex quantifiers).

## Novelty

This is parametric B-rep CAD geometry at native double precision. The
nearest local families with the same layout (interleaved xyz float64) are
measured or estimated point clouds:

- `megascenes_colmap_sfm_point_xyz_f64`: structure-from-motion
  triangulations in arbitrary scene units;
- `orex_ola_l2_lidar_point_xyz_f64`: asteroid lidar returns.

Those values are noisy continuous estimates. CAD coordinates are designed:
they hold many exactly repeated round constants (shared vertex and edge
coordinates, imperial and metric dimensions) interleaved with computed spline
and intersection values. The nearest modality is tessellated mesh vertices in
float32 (`modelnet10_off_mesh_vertices_f32`). `novelty.py` found no match for
Onshape, ABC, STEP/CARTESIAN_POINT or the NYU archive in the recipes,
registry, ledger or downstream corpus. Byte-level redundancy against the
point-cloud families is for `zlsim.py gate` to decide after the build.
