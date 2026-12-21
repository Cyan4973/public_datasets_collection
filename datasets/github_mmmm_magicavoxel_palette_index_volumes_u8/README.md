# Mini Mike's Metro Minis: MagicaVoxel palette-index volumes (uint8)

Hand-authored voxel-art models by Mike Judge
([mikelovesrobots/mmmm](https://github.com/mikelovesrobots/mmmm), CC BY 4.0),
made in MagicaVoxel and stored as `.vox` version 150 single-model files. Each
selected model becomes one dense `uint8` volume over the model's declared
`SIZE` grid. A cell holds the MagicaVoxel palette slot (1-255) of its solid
voxel, or 0 if it is empty.

## Source and pinning

- Repository commit `149a03053a1992cdfbd1a1cc041598f4aea53e75` (master,
  2018-02-02). Files are fetched from
  `raw.githubusercontent.com/mikelovesrobots/mmmm/<commit>/vox/<file>`.
- `sources.tsv` lists the 212 pinned files (pin rule below) with exact byte size, git blob
  SHA-1 (the content hash in the pinned commit's tree), SIZE dimensions and
  XYZI voxel count. `download.sh` checks all of them.
- `discover.sh` documents how the list was resolved. The GitHub REST API is
  rate-limited from the collection network, so it does a blob-less partial
  clone for the tree listing and blob ids, then 128-byte range GETs for the
  `.vox` headers. It rebuilds `sources.tsv` in `/tmp` and diffs it against the
  committed copy.
- License: the `LICENSE` file starts with "This work is licensed under Creative
  Commons Attribution 4.0 International". The README "Licensing" section says
  the models are CC BY 4.0. Both files are pinned by sha256 and checked for
  that text. Attribution: "Additional Artwork by Mike Judge".

## Selection rule (scope)

Three pinned rules apply in sorted name order. `download.sh` still fetches all
212 files of the pin rule. The other two rules run in `build.sh`, and
`verify.sh` re-implements them independently.

1. **Pin rule (download): at least 1,000 solid voxels.** 212 of the 487
   `vox/*.vox` files at the pinned commit have a single XYZI chunk this large:
   93 `obj_`, 63 `scene_`, 37 `veh_`, 9 `alien_`, 8 `env_`, 1 `chr_` and
   `piano`. The rule drops most small figures: 95 of the 96 `chr_*`
   characters, all `mob_*`, and many small props. **This recipe does not
   cover the character models.** All 487 files share one header layout (v150,
   `SIZE` then `XYZI`, then `RGBA`), and no two are byte-identical (all git blob
   ids differ).
2. **Minimum occupancy (build, applied before dedup): more than 5% solid.** A
   model is kept only if `20*solid_voxels > SIZE_x*SIZE_y*SIZE_z`. This rule
   excludes 13 models, listed in `build_stats.json` under `excluded_sparse`:
   `obj_busstop` and 12 `scene_*` dioramas (bus, carflip, corner, crucifix,
   grave, house2, orgy, park4, store6, sumo, train, zombies). These are small
   set pieces on mostly empty 126x126x64-class grids; for example,
   `scene_house2` is 98.2% empty. An excluded model can never serve as the
   kept representative in rule 3.
3. **Recolour / near-twin dedup (build).** The artist made colour variants by
   switching palette slots, so variants are not byte-identical and need a
   geometric test. Each surviving model becomes a voxel map translated to its
   own solid bounding-box minimum, `A = {(x-xmin, y-ymin, z-zmin): colorIndex}`.
   A is compared with every already-kept map B where
   `0.95*|B| <= |A| <= |B|/0.95`. Over the key union U:
   - `J = |keys(A) ∩ keys(B)| / |U|` (mask overlap);
   - `E` = cells present in both with an equal index, divided by `|U|`;
   - `M` = for each candidate value a (0 = absent), the largest count of U
     cells paired with any single kept value b, summed and divided by `|U|`.
     This is the share of U explained by the best value mapping.

   The candidate is dropped if `(J >= 0.98 and M >= 0.98) or E >= 0.95`. The
   reason cited is the first matching kept model in name order. 73 files are
   dropped and listed under `dropped_near_twins`, each with `near_twin_of`, J,
   E and M. Examples:
   - `obj_container2-4` → `obj_container1`;
   - `obj_house4a-d` → `obj_house4`;
   - `obj_story01a/01b/03*/05*/06*` → `obj_story01`;
   - `veh_mini2-5` → `veh_mini1`;
   - `veh_wagon2-4` → `veh_wagon1`;
   - `obj_store04/16/16b` → `obj_store02`;
   - `obj_house7b` → `obj_house7` (a slot swap).

Emitted: **126 models**, namely 51 `scene_`, 38 `obj_`, 21 `veh_`, 9 `alien_`,
5 `env_`, 1 `chr_` and `piano`. Kept models are emitted whole over their
declared `SIZE` grid. They are never cropped to the bounding box, tiled or
sharded.

## Conversion

The parser (`scripts/magicavoxel.py`, pure stdlib) walks the chunks generically
(id, content size, children size). It rejects the file in any of these cases:

- the version is not 150;
- MAIN does not span the file, or a chunk has nested children;
- the file contains `PACK`, `nTRN`, `nGRP` or `nSHP`;
- there is more than one `SIZE` or `XYZI`;
- an unknown trailing chunk appears (only `RGBA`/`MATT`/`MATL`/`LAYR`/`rOBJ`/`rCAM`/`NOTE`/`IMAP` are tolerated, and they are ignored);
- a coordinate is outside `SIZE`;
- an XYZI entry has colorIndex 0, or a cell appears twice.

Each XYZI entry `(x, y, z, colorIndex)` is written to `x + X*(y + Y*z)` in a
zeroed array of `X*Y*Z` bytes: x fastest, z (MagicaVoxel "up") slowest. The
palette (`RGBA`) is not emitted. Values are the source index bytes, unchanged.

XYZI is MagicaVoxel's sparse encoding of the declared volume, and its stored
order is not spatial. The dense raster is the volume the file defines.

Output:
`samples/<id>/magicavoxel_palette_index_u8/<model>.u8`, one file per model.
Each index row also carries `shape_zyx`, `solid_voxels`, `zero_fraction`,
`distinct_values`, `sample_sha256`, and the source file and blob.

## Realized output

126 samples and 32,540,643 values/bytes, with 7,082,905 solid voxels and 145
distinct palette slots. That is **78.2% zeros overall** (0.7823). Sample sizes
range from 1,152 to 1,322,336 cells, with a median of 98,304 (mean of the two
middle values).

## Fill (empty cells)

Per-sample zero fraction is 0.0 / 0.578 / 0.946 (min / median / max). No sample
is 95% or more empty, since the occupancy rule removes anything at 95% or above.
37 models are at least 80% empty (36 `scene_*` dioramas and one `chr_`); they hold 20.2 MB of
the 32.5 MB. The Strict v2 fill warning (mode share >= 0.8) is therefore
expected on this series. Value 0 is MagicaVoxel's reserved empty index, so
these cells are authored geometry (air), not filler for missing data. The
overall fill is comparable to the accepted SuperTux tilemap family (78.9%
empty). `build_stats.json` lists the per-sample zero fraction.

## Strict v2 check (126-sample build)

Run with `tools/autocollect/strict_v2.py gate` on the repaired build
(2026-12-21). Verdict **STRONG**, not redundant. There are no sibling clones
(single series) and no interleave warning.

- Compression: own best_bf 95.97 (top op `zl.field_lz`) against a production
  geomean of 69.03, a gap of -10.9%.
- The nearest family is the local NIC ice-chart total-concentration codes
  (`nsidc_g02172_..._u8`): fdist 0.408, d_bf 1.33, c_top3 1.48.
- Next are `tr_train:fikor_ppi_0p5_hclass_qc_u8` (fdist 0.569, d_bf 0.41,
  c_top3 0.74) and `tr_ood:coco_panoptic_category_id_u8` (fdist 0.580,
  d_bf 0.19, c_top3 0.19).
- All neighbours are far from the clone thresholds (0.15 / 0.05 / 0.10).

The only flag is the fill warning: the mode share on the samples Strict v2
checked was 0.916.

## Scripts

- `download.sh` fetches README/LICENSE and the 212 `.vox` files (~42.1 MB),
  then validates size, git blob id and strict structure.
- `build.sh` runs the parser self-test on synthetic valid and invalid files and
  on synthetic recolour / shifted / edited maps for the twin scores, then writes the samples, `samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/verify_vox.py`, a separate parser that does not
  import the build module. It rebuilds every raster from the `(x, y, z) -> c`
  map and compares bytes. It re-implements the occupancy and near-twin rules on
  its own and fails in any of these cases:
  - an emitted sample breaks either rule;
  - a file was not emitted and neither rule justifies it;
  - the recomputed `excluded_sparse` or `dropped_near_twins` lists (file and
    representative) differ from `build_stats.json`.

  It also checks the index fields, the manifest `sample_count` and
  `total_size_bytes`, the build_stats median, the floors, and that no sample is
  constant.
