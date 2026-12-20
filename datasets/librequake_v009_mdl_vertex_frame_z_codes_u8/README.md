# LibreQuake v0.09-beta alias-model vertex-animation codes (uint8)

Native 8-bit packed vertex positions of the animated alias models (Quake MDL,
ident `IDPO`, version 6) in the BSD-3 LibreQuake v0.09-beta tree. One sample
per model and axis. Each sample holds the axis code of every vertex of every
stored animation frame, frame-major with vertex index minor.

## Source and license

- Files: `https://raw.githubusercontent.com/lavenderdotpet/LibreQuake/v0.09-beta/lq1/progs/<name>.mdl`.
  There are 82 files, 11,971,958 bytes in total, each pinned by size and git
  blob SHA-1 in `scripts/progs_mdl_pins.tsv`. The tag is commit
  `d1515ca9bc01e590f2d54dc496f55c9a4ed72369`. The list was resolved from a
  blobless `git clone` of the tag plus `git ls-tree`, with sizes from HTTP
  `Content-Range`. `download.sh` makes no GitHub API calls, because the
  anonymous API is rate-limited to 60 requests per hour.
- License: BSD-3-Clause, from `docs/COPYING` ("Copyright (c) 2019-2023
  Contributors to the LibreQuake project").
  `docs/README-IMPORTANT-LICENCE-INFO` says: "bsd3 is permissive and is what
  all the models textures and sounds are under / gpl2 is more restrictive and
  just applies to the quakec, progs.dat and pop.lmp". The `.mdl` files are
  models. Both texts are pinned by size, blob SHA-1 and SHA-256, and the
  download fails if either text changes.

## Relation to `librequake_v009_bsp_baked_lightmap_u8`

The accepted lightmap recipe uses the compiled maps (BSP `LIGHTING` lumps)
inside the release `full.zip`. This recipe uses a different set of files, the
raw `lq1/progs/*.mdl` repository files, and a different modality: quantized
mesh vertex animation rather than baked illumination. It never reads
`full.zip`.

## Format and decode

The parser is in `scripts/lq_mdl.py` and uses only the standard library. It
follows the id `modelgen.h` layout:

- an 84-byte header
- skins (group flag 0 means `w*h` bytes; otherwise `count`, `count` float
  intervals, then `count*w*h` bytes)
- ST verts (`12*numverts`)
- triangles (`16*numtris`)
- frames (type 0 is a simple frame: 4-byte bboxmin, 4-byte bboxmax, 16-byte
  name, then `numverts` 4-byte `trivertx_t`; any other type is a group:
  `count`, 8-byte group bbox, `count` float intervals, then `count` simple
  frames).

The standard body must end exactly at the end of the file, or at a block that
starts with `QMEX`. That block is an exporter extension appended to 9 of the
82 files (boss, eyes, flame, flame0, flame2, laser, spike, tarbaby,
teleport). Vanilla engines ignore it and so does this recipe; its byte count is
recorded per model.

Each `trivertx_t` holds `v[0..2]` (X, Y, Z codes) and `lightnormalindex`. The
engine position is `scale[k]*v[k] + translate[k]`, using the per-model float
header values, which the index keeps as metadata. Series:

| series | byte lane | meaning |
|---|---|---|
| `mdl_vertex_frame_x_code_u8` | 0 | X (forward) code |
| `mdl_vertex_frame_y_code_u8` | 1 | Y (lateral) code |
| `mdl_vertex_frame_z_code_u8` | 2 | Z (vertical) code |

The axes are de-interleaved into homogeneous streams, never interleaved. The
normal index, skins, ST coordinates and triangles are not emitted.

All three axes are kept. On the built output, `tools/autocollect/strict_v2.py
gate` reported no intra-recipe sibling clones and no cross-corpus clones
(verdict STRONG). The axes differ measurably:

| axis | best_bf | top op | mode share | nearest family (fdist) |
|---|---|---|---|---|
| X | 1.756 | `delta_int` | 0.099 | imos_atf pressure_adc_u8 (0.400) |
| Y | 2.115 | `tokenize_numeric_sorted` | 0.168 | spdf_isis2 ionogram ampl (0.361) |
| Z | 1.604 | `delta_int` | 0.186 | ncei fof2_0p1mhz_u8 (0.347) |

The Y lane compresses best, which fits the near mirror symmetry of
characters about the lateral plane.

## Selection rule

Every pinned model is parsed. A model is kept if its stored simple frames
(including frame-group sub-frames) contain at least two distinct `trivertx`
arrays, which marks genuine vertex animation. Of the 82 files, 28 are kept and
54 are excluded:

- `excluded_static_single_frame`: 33 single-frame items, gibs and
  projectiles, with 10 to 382 values per axis each. They are a different regime
  (one pose, no temporal structure) and are tiny records.
- `excluded_replicated_single_pose`: 20 models whose frames are all
  byte-identical copies of one pose. The `h_*` gib heads and `b_*_key` store
  it 250 times, `h_shams` 94 times, the `g_*` weapon pickups 7 to 9 times,
  `invulner` 5 times and `w_spike` 4 times. This is padding, not animation, and zlib compresses
  it to about 1%.
- `excluded_duplicate_of:<model>`: complete frame data byte-identical to an
  earlier kept model (`flame0` = `flame`).

Kept models are emitted complete, with no frame dropped or reordered. Repeated
frames inside a real animation stay. `filtered/<id>/model_inventory.json` lists
every model with its counts and status.

The screener's alternative was to keep all 82 models (median about 1,275
values). It was not used because 54 of the 82 models, holding 20.7% of the values
(225,253 of 1,088,173 per axis), would then be single-pose replication or 9 to 400-value static
meshes.

## Realized scope

28 kept models, 862,920 values (bytes) per axis, 2,588,760 primary bytes in
total across 84 samples. The median sample has 13,660 values. The smallest
are `laser` (9 vertices x 5 frames = 45) and `s_light` (246), and the largest
is `player` (801 x 143 = 114,543). Kept models: boss, demon, dog, enforcer,
fish, flame, flame2, hknight, knight, laser, ogre, oldone, player, s_light,
shalrath, shambler, soldier, tarbaby, v_axe, v_light, v_nail, v_nail2,
v_rock, v_rock2, v_shot, v_shot2, wizard, zombie. The eight `v_*` view
weapons are short firing animations of 5 to 10 frames.

## Scripts

- `download.sh`: fetches the 2 license texts and the 82 models with
  `curl --retry` and checks each file's size and git blob SHA-1. It then runs
  `lq_mdl.py check-downloads`, which requires IDPO v6 and an exact parse with
  an optional QMEX trailer.
- `build.sh`: parser self-test on synthetic MDLs (skin groups, frame groups,
  QMEX trailer, truncation, foreign trailing bytes), then the build.
- `verify.sh`: `scripts/mdl_verify.py`, an independent cursor-based re-parse
  of all 82 files that re-applies the rule and re-derives every sample
  byte-for-byte. It also checks the index fields, sha256 and min/max, rejects
  constant or duplicate samples, and checks the manifest totals and floors.
