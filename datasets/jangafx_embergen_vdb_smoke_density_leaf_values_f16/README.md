# jangafx_embergen_vdb_smoke_density_leaf_values_f16

Smoke density voxels from JangaFX EmberGen's CC0 "Ground Explosion" free VDB
animation. EmberGen is a real-time GPU sparse fluid solver. The values are
OpenVDB v224 `Tree_float_5_4_3_HalfFloat` leaf buffers, stored natively as
IEEE binary16. Each sample is one simulation frame: every 8x8x8 leaf brick of
the frame's `density` grid in file order.

## Source and license

- Page: https://jangafx.com/software/embergen/download/free-vdb-animations
  ("These free VDB simulations are licensed as CC0 (Public Domain) so you are
  free to use them however you want!").
- Object: `GroundExplosionVDB.zip` on MediaFire (quick key `vm64xg0vta64qgl`),
  694,118,838 bytes, SHA-256 `47c2c1d3…dc7b9` according to the anonymous
  `api/1.5/file/get_info.php`.
- The zip carries `README.txt` ("…we've licensed them under CC0 - Public
  Domain…") and `LICENSE.txt` (CC0 1.0 legal text). `download.sh` fetches both
  and requires the CC0 statement in each.

## Scope

- Pack: GroundExplosion only. It has 200 frames, written by EmberGen 0.7.5.7 at
  sim resolution 287x287x319 with 1-unit voxels.
- Frames: 0010 to 0174, every 4th frame, 42 frames in all
  (`scripts/members.tsv`). This skips frames 0–9, the near-empty ignition, and
  frames 175–199, where the smoke dissipates (188–199 are empty 1.7 KB files).
- Download: 171.8 MB of zip byte ranges, about 330 MB once inflated. Primary
  output is 247,523,328 bytes (123,761,664 binary16 values) in 42 samples of
  1.3–4.6 M values each (median 3.09 M).

### Packs left out, and why

- SmallCampfire (62 MB zip): density is nearly two-valued, with about 72% of
  leaf voxels at 0 and about 19% pinned at a 0.0029984 cap, and the range is
  about 250x below the explosion's 0–0.8. That is a different regime, so it
  is not mixed in.
- CloudPack: 10 static cloud variants with one frame each, made by a
  cloud-generator scene rather than a time-evolving sim. Different generation
  process.
- IndustrialChimney, Tornado, GrenadeDust, DustShockwave, FirePlume and
  AerialExplosion (all over 1 GB): MediaFire sends their file pages through
  `?action=check` to a Cloudflare "Just a moment" challenge. No anonymous,
  challenge-free link exists, so they are out of scope.
- The six `.rar` packs need a RAR decoder, which stdlib does not have.

## Decoding

`scripts/vdb_half.py` is a small pure-stdlib OpenVDB reader:

- header: magic, version 224, grid descriptors with offsets
- grid: compression flags (must be 0), metadata (`is_saved_as_half_float` must
  be true, `file_compression` must be `none`), `UniformScaleTranslateMap`
  transform, buffer count 1
- root: background and tiles are float32 even in half mode
- InternalNode<5> and InternalNode<4>: child and value masks, metadata byte 6,
  binary16 tile arrays
- leaf topology masks
- leaf buffers: 64-byte mask, metadata byte (must be 6 =
  NO_MASK_AND_ALL_VALS), then 512 binary16 values

Every other encoding fails loudly. Checks on each frame:

- topology ends exactly at `block_pos`
- `block_pos + leaves*1089 == end_pos`
- each buffer mask equals its topology mask
- active leaf voxels plus the voxels of active InternalNode<4> tiles equal the
  `file_voxel_count` metadata
- the active-voxel bounding box, computed from leaf voxels and active tile
  extents, equals the `file_bbox_min`/`file_bbox_max` metadata
- active tiles are 8x8x8 only (no larger tiles), and child and value masks
  never overlap

Active tiles: from frame 0154 on, OpenVDB prunes uniform 8^3 bricks into
single-valued active tiles on InternalNode<4> (5, 21, 110, 289, 450 and 187
tiles in frames 0154–0174, values about 0.002–0.011). Those voxels are stored
as one tile value, not as a leaf buffer, so they are not in the samples. This
is the "stored leaf buffers" representation, not a dense re-expansion.
`ingest_stats.json` records the per-frame tile count, voxel count and value
range.

I self-tested the reader on synthetic v224 files with two grids, a root tile,
two root children, nested internal nodes and random leaves (byte-exact). It
rejects metadata byte 2, compression 4, a non-half grid type and truncation.

`verify.sh` does not walk the tree. It re-reads the header, jumps to the
density grid's buffer block, slices fixed 1089-byte leaf records, and
byte-compares the result with every sample. It also checks:

- that leaf-active voxels plus the index's `active_tile_voxels` equal
  `file_voxel_count`, and that the remainder is a multiple of 512
- finiteness and non-negativity
- index min/max against the stored f16 values
- that no sample is degenerate (at least 64 distinct values, at least 5%
  nonzero)
- the manifest totals

## Realized value range

Within leaves, nonzero voxels are exactly the active voxels, and every
inactive voxel is 0.0. The per-frame maximum is about 1.16–1.27 in the early frames (0010–0018), rises
to 1.75 at frame 0078, then decays to 0.023 at frame 0174. The global range is
0 to 1.746. Distinct binary16 values per frame run from 3.4 k to 9.6 k.

## Output

- `samples/<id>/embergen_ground_explosion_density_f16/ground_explosion_NNNN.f16le.bin`:
  raw little-endian binary16. `float_format = "ieee754"`.
- `index/<id>/samples.jsonl`: one row per frame, with frame, timestep,
  simulation_time, leaf_count, active_voxels, active_tile_count and
  active_tile_voxels.
- `filtered/<id>/ingest_stats.json`: per-frame stats (zeros, distinct values,
  inactive nonzero count, bbox).

Inactive voxels inside leaves are stored as 0.0 (background) and kept. The
`flames` grid in the same files, internal-node tile arrays and root tiles are
not emitted.
