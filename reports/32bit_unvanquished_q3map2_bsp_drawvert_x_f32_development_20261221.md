# Unvanquished q3map2 BSP drawvert x / z float32 development

## Outcome

`unvanquished_q3map2_bsp_drawvert_x_f32` is accepted. It holds the native little-endian float32 x and z world coordinates (Quake units) of the DRAWVERTS lump (lump 10) of every compiled map in the official Unvanquished 0.56.2 game release. Values are copied bit-exactly in stored vertex order, one compiled map per sample.

The material is the same kind as the blocked `xonotic_q3map2_bsp_drawvert_x_f32`: q3map2-compiled game-level geometry, i.e. grid-snapped, low-cardinality, heavily repeating lattice floats. It comes from a different game, different authors and an explicit Creative Commons grant. That is the CC-licensed path the Xonotic retry condition describes. It is a new source in a known modality: 32-bit mesh_geometry already exists through modelnet10, polyhaven and objaverse.

## Source and rights

- **Source:** 11 map packages, `https://dl.unvanquished.net/pkg/map-<name>_<version>.dpk` (zip), totalling 163,380,180 bytes:
  - antares_1.1, chasm_1.3, forlorn_0.16, parpax_2.8, perseus_1.1, plat23_1.14
  - spacetracks_1.2, station15_1.2, thunder_1.4, vega_1.5, yocto_1.1
- **Scope:** this is the complete map set of `release/unvanquished_0.56.2.zip`. Its central directory (626,828,717-byte zip, read by range request) lists exactly these 11 `pkg/map-*.dpk`, with matching sizes and CRC32.
- **Exclusions:**
  - Older revisions on the package server are re-compiles of the same levels.
  - `usstremor_1.1` is not in the release and ships a separate LICENSE.
  - The `/old-maps/` Tremulous ports have unverified licences.
- **Pinning:** `files.tsv` pins size, official md5 (release `pkg/md5sums`), release-zip CRC32, the dpk central-directory sha256, and the BSP member CRC32 and size. `download.sh` records full-file sha256 in `SHA256SUMS`.
- **Licence:**
  - Each package README carries the grant: CC BY-SA 3.0 for 10 maps, CC BY-SA 4.0 for parpax.
  - The about files license the `.map` sources under the same terms.
  - Third-party items with other terms are textures and sounds only (CC BY 3.0, CC Sampling Plus, one CC BY-NC sound, Lunaran's NC q4power textures). None are emitted.
- **Baked misc_model geometry**, inventoried from each `.map`:
  - parpax: mgturret by chris807, CC BY-SA 4.0.
  - spacetracks: chair and sandal, the author's own.
  - station15: tree01a by Lloyd Morris (CC BY-SA 3.0); mundo_tree2a by yughues (public domain); the author's own models.
  - vega: models by Ingar, Karvajalka, Thorn, f0rqu3, gareth and KOsAD. All are credited and thanked, and covered by "The map … and related assets are available under the conditions of the CC BY-SA 3.0 license".
  - antares, chasm, forlorn, perseus, plat23, thunder and yocto have no misc_model.
- **Residual risk:**
  - vega's KOsAD props, "taken from the Tremulous map Metro" (3,123 vertices), and gareth's fire extinguisher (391 vertices) have no per-asset licence beyond vega's package-wide grant. That is 1.27% of vega and 0.18% of each series.
  - Package-level grants govern under the SuperTuxKart precedent, and no withdrawal or failed-claim signal exists (contrast the Freedoom exclusions).
  - If the owner prefers a stricter line, removing vega's row from `files.tsv` (and `EXPECTED_MAPS`) is a trivial follow-up.
- **Attribution:** per-map authors and licence are in the manifest citation and in every index row. Share-alike applies to redistributed derivatives.

## Shape and conversion

- **Natural record:** one compiled map, `maps/<name>.bsp` inside one release dpk.
- **Decode** (stdlib only):
  1. `zipfile` inflate, with CRC32 checked against the pin.
  2. Parse the 144-byte IBSP header: magic `IBSP`, version 46, 17 (offset, length) lumps, bounds checked.
  3. Require the lump 10 length to be a positive multiple of 44.
  4. Copy uint32 word 0 (x) and word 2 (z) of every 11-word `drawVert_t`, bit-exactly, in stored order.
- **Missing values:** NaN or Inf is fatal; the format has no missing values.
- **Index min/max** are computed from the stored float32.
- **Omissions:** y is omitted as x's horizontal sibling. st, lightmap, normal and colour are not emitted.
- **Material:** brush-face vertices on editor-grid lattices, Bezier patch control-point grids (the manifest's word "tessellated" is imprecise; the engine tessellates at load), and baked model triangles.

## Accepted output

| series | samples | values | bytes | median | min | max |
|---|---:|---:|---:|---:|---:|---:|
| drawvert_x_f32 | 11 | 1,959,142 | 7,836,568 | 172,610 | 25,504 (plat23) | 291,713 (perseus) |
| drawvert_z_f32 | 11 | 1,959,142 | 7,836,568 | 172,610 | 25,504 | 291,713 |

- Primary total: 22 samples, 3,918,284 values, 15,673,136 bytes.
- Aggregate verify sha256: `805d7bdeccfffe61d782d60bea32e6755892f7cb2607c18073a8c22ee5303413`.
- Strict v2: **STRONG**.
  - x: best_bf 9.22, top op `zl.delta_int`, gap -9.15%. Nearest is `gdelt_events_goldstein_daily` (fdist 0.541, d_bf 0.214, c_top3 0.560).
  - z: best_bf 13.08, top op `zl.tokenize_numeric_sorted`, gap -14.13%. Nearest is `mpc_gnatsgo_nccpi3all_crop_productivity_f32` (fdist 0.346, d_bf 1.09, c_top3 1.13).
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS, with no warnings.
- **Verify:** my own `verify.sh` run returns verify_ok with the sha256 above. verify_unv.py shares no code with the build: it uses `struct.iter_unpack('<11I')`, compares bytes and recomputes stats and manifest totals.
- **Local build:** build.sh / build_unv.py use local files only. A grep finds no network or credential code outside the curl calls in `download.sh`.
- **Integrity:**
  - I recomputed CRC32 over all 11 local dpks; each equals the release-zip CRC.
  - I read the release zip's central directory (3,749-byte CD, 43 entries) by range request. Its map entries are exactly the 11 pinned dpks, with matching sizes and CRCs.
- **Bytes** (all 22 samples inspected with `struct`):

  | | x | z |
  |---|---|---|
  | integer share | 0.64-0.98 | 0.73-0.997 |
  | distinct values per sample | 876-13,254 | 201-7,173 |

  - Exponents reach 2^15, so this is honest f32.
  - No NaN, Inf or -0.0.
  - The largest single-value share is about 3.6%.
  - About 50% of consecutive values repeat (planar faces).
  - Cross-map xyz-triple containment peaks at 0.31% (station15 in spacetracks).
- **Patch surfaces:** all 189 in plat23 have numVerts = w×h with odd dimensions, so they are control-point grids.
- **Rights:**
  - I extracted and read every README and about file from the local dpks.
  - The vega README and about file and the chasm README are byte-identical to the UnvanquishedAssets GitHub master copies.
  - I fetched res-buildables `models/buildables/mgturret/license.txt`: "model and textures licensed under CC BY-SA 4.0".
  - I counted vega vertices by shader: 48,543 on `models/*` surfaces, of which KOsAD accounts for 3,123 and sectorb17 fire_ex for 391.
- **Novelty:**
  - `--terms` hits only this candidate and the blocked Xonotic recipe.
  - `--type/--instrument/--archive` gives 1/0/0 (Freedoom 16-bit vertexes).
  - `--url` crashes on the known IPv6 parse bug; a manual grep of datasets/, staging/ and attempts/ finds no unvanquished or tremulous hit.
  - `--vocabulary` shows 32-bit mesh_geometry exists, so the label is `new_source`.
- **Logs:**
  - `.data/logs/unvanquished_q3map2_bsp_drawvert_x_f32/{download,build,verify}.latest.log`
  - Judge scratch: `/tmp/autocollect/unvanquished_q3map2_bsp_drawvert_x_f32/` (`scr/inspect.py`, `scr/xmap.py`, `scr/relcd.py`, `lic/`, `web/`)
