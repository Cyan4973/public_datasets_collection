# MagicaVoxel palette-index voxel volumes (uint8) development

## Outcome

Accepted `github_mmmm_magicavoxel_palette_index_volumes_u8`, after one repair cycle. Each sample is one whole hand-authored MagicaVoxel model from Mike Judge's *Mini Mike's Metro Minis*: a single-model `.vox` v150 file. It is decoded into a dense uint8 volume over the model's declared `SIZE` grid. Each cell holds the model's palette slot (1-255) for a solid voxel, or 0 for an empty cell (MagicaVoxel's reserved empty index).

Categorical rasters and volumes are a known modality at 8 bits: segmentation label maps, GeoTOP lithology voxels, Freedoom palette textures, swisstopo palette maps and the SuperTux tilemap. This is the first voxel-art palette volume, so the novelty is `new_content_same_modality`. Strict v2 measures it as STRONG.

The first build had two faults:
- about 35% of its samples were palette-slot recolours or near-twins;
- 13 sparse dioramas were at least 95% empty.

The repair added two pinned rules, applied in build and re-implemented independently in verify: keep only models more than 5% solid, then drop recolours and near-twins.

## Source and rights

- Repository: `github.com/mikelovesrobots/mmmm`, pinned at commit `149a03053a1992cdfbd1a1cc041598f4aea53e75` (2018-02-02). Files are fetched from `raw.githubusercontent.com/<repo>/<commit>/vox/<file>`.
- Pin: `sources.tsv` lists 212 `vox/*.vox` files with at least 1,000 XYZI voxels, out of 487. Each entry carries exact size, git blob SHA-1, SIZE and voxel count. The pinned files total 42,112,316 bytes.
- License: CC BY 4.0.
  - `LICENSE` (sha256 `97cd45fb…c360`) begins "This work is licensed under Creative Commons Attribution 4.0 International".
  - The README "Licensing" section (sha256 `a2403796…fc7d`) says "These models are licensed under Creative Commons Attribution 4.0 International". The README names `/vox` as "the original models in .vox format".
  - Attribution: "Additional Artwork by Mike Judge". The manifest carries a change notice (sparse XYZI decoded to dense rasters; palettes not redistributed).

## Shape and conversion

- Natural record: one `.vox` file, `MAIN > SIZE + XYZI [+ RGBA]`.
- Parser: pure stdlib. It rejects:
  - a version other than 150;
  - a MAIN that does not span the file, or nested children;
  - `PACK`, `nTRN`, `nGRP` or `nSHP` chunks;
  - more than one `SIZE` or `XYZI`;
  - unknown trailing chunks;
  - out-of-range coordinates, colorIndex 0 and duplicate cells.
- Conversion: each `(x, y, z, colorIndex)` is written unchanged at `x + X*(y + Y*z)` in a zeroed `X*Y*Z` array, so x is fastest and z (up) slowest. No remap, palette lookup, crop or tile. RGBA is not emitted.
- Selection, in sorted name order:
  1. pin: at least 1,000 voxels (212 files; most of the `chr_*` characters fall below this and are stated as not covered);
  2. occupancy: keep only if `20*solid > cells` (excludes 13: `obj_busstop` and 12 `scene_*` dioramas);
  3. recolour/near-twin dedup on bounding-box-aligned maps against kept models within a 0.95 size ratio, dropping when `(J≥0.98 and M≥0.98) or E≥0.95` (drops 73).

## Accepted output

- Primary samples: 126 (series `magicavoxel_palette_index_u8`)
  - 51 scene, 38 obj, 21 veh, 9 alien, 5 env, 1 chr, 1 piano
- Primary values / bytes: 32,540,643
- Solid voxels: 7,082,905. Distinct palette slots: 145.
- Overall zero fraction: 0.7823. Per sample: min 0.0, median 0.578, max 0.946.
- Sample size: 1,152 to 1,322,336 values (median 98,304)
- Compressibility: zlib-6 113.7x and xz-1 157.9x overall; per-sample zlib 11.7x (`veh_mini1`) to 433x (`scene_house4`)
- Aggregate SHA-256 of the samples in sorted name order: `06ed78b95282f4c2b1c5563e0725f61cfa016b56c2f3d7a94b313f2db1c4dc0e`
- Strict v2 STRONG:
  - own best_bf 95.97 (`zl.field_lz`) against a production geomean of 69.03, a gap of −10.9%;
  - nearest family local NIC ice-chart total-concentration codes: fdist 0.408, d_bf 1.33, c_top3 1.48;
  - no redundant, sibling or interleave flags;
  - fill warning (mode share 0.916), justified below.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself and it reproduced the counts above. verify_vox.py does not import the build module. It re-parses all 212 files, compares every emitted raster with its own reconstruction, and re-implements the occupancy rule with exact Fractions and the J/E/M rule with its own contingency table. It requires the `excluded_sparse` and `dropped_near_twins` lists, file and representative, to match build_stats.
- **Local-only build:** build.sh and verify.sh read only `.data/downloads/`, with no network calls. `discover.sh` is documentation only.
- **Bytes:**
  - In my own decode of six samples (obj_house4, veh_car4, scene_store11, alien_saucer2a, piano, chr_army4a), every XYZI entry matches the raster, and the solid count equals N.
  - The z-occupancy profiles are coherent 3D objects: the house floor is full at z=0 and the roof tapers; the saucer is a symmetric lens.
- **Drops:** I reviewed all 73. They are recolours with the same mask and a consistent slot swap (J=1, M≈1, low E: containers, house4/5, minis, wagons, trucks, suvs) or near-twins with E≥0.95 (story01/03/05/06, store04/09/11/12/16, grass1b-d).
- **Residual redundancy (not blocking):**
  - The specified M only scores the candidate→kept direction. Four same-mask recolours therefore survive, where the later model is a slot-merging function of the earlier one: `obj_house5c` (J 0.9995, M 1.000 in the reverse direction), `obj_house8a` (0.996 / 0.995), `veh_car3` (1.0 / 0.994) and `env_grass1a` (a flat slab). They total 531,616 B, 1.6% of the bytes.
  - All other kept pairs have E ≤ 0.94: storefront, house and saucer variant series.
  - Among scenes on a shared canvas, `scene_church1` lies mostly inside `scene_store9`, which lies 93% inside `scene_store11` (E over the union 0.825). These are edited city-block dioramas, not near-twins.
  - I judged this residual too small to spend the last repair on.
- **Palette:** 203 of the 212 files share one RGBA palette (`e5fd448e2e…`). 5 kept files carry no RGBA and use MagicaVoxel's default palette: obj_boxingring, obj_house7, scene_sacrifice, scene_tentcity and scene_tentcity2. The values are still palette-slot codes from the same tool.
- **Fill:** 0 is MagicaVoxel's empty index, so these zeros are authored air, not missing data. Models above 95% empty are excluded. Accepted precedents have comparable fill: SuperTux tilemap at 78.9% empty and GeoTOP lithology at 69.8% fill.
- **Rights:** I read the pinned LICENSE and README text myself. The grant covers the models. No credentials appear in any script, and there is no personal data.
- **Novelty:**
  - novelty.py `--terms` finds no other recipe, registry row or ledger row for MagicaVoxel or mmmm.
  - `--type/--instrument/--archive` return 0/0/0.
  - `--url` crashes on an existing recipe URL (a tool bug), so I grepped datasets/, staging/, the registry and the ledger by hand: only this candidate.
- **Volume:** 126 samples and 32.5 MB from a 42.1 MB download. This is the whole population left after the pinned rules.
