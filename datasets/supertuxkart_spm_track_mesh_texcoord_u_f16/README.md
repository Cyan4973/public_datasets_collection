# SuperTuxKart 1.5 static track/scenery meshes — texture coordinate U (IEEE binary16)

One sample per compiled static `.spm` mesh file from the SuperTuxKart 1.5 asset
release: the first-UV-set **U** coordinate of every UV-bearing vertex, copied
unchanged from the half-float words the STK Blender SPM exporter writes.

- Source: `https://github.com/supertuxkart/stk-assets-mobile/releases/download/1.5/stk-assets.zip`
  (release tag `1.5`, commit `4fbdf817a60ef49717cadd436173003bdbaa82f8`;
  228,773,938 bytes, 4,559 entries; README: "stk assets for downloading in
  mobile stk", i.e. the compiled `data/` tree of the 1.5 game).
- Format reference: `stk-code/src/graphics/sp_mesh_loader.cpp` at commit
  `d9801c670f13b46e3d522c476ba5550123b03eff` (read as documentation only).
- Series: `texcoord_u_f16` (primary, `float`/16, `float_format = "ieee754"`,
  little-endian).

## Access (download.sh)

Range requests only; the 229 MB zip is never fetched whole.

1. Central directory + EOCD (bytes 228,299,738..228,773,937, 474,200 bytes),
   sha256 `55c43d09…a710` pinned in `scripts/stkzip.py` together with the
   EOCD geometry, so every member offset, size and CRC-32 is pinned.
2. All 139 `*/licenses.txt` members (Debian DEP-5 copyright files).
3. The 226 meshes chosen by `scripts/mesh_selection.py` (about 33.1 MB
   compressed, 63.0 MB inflated).

For each member the script fetches the local header + name + 1 KiB slack +
compressed bytes. It re-reads the name, method and extra length from the
*local* header, inflates (raw deflate, `zlib` wbits −15) or copies (stored)
the data, and requires the central-directory size and CRC-32. Meshes must
start with `SP`. Counts (139 / 226) are asserted. Re-runs skip members that
already validate.

## License selection

There is no global license. Each asset directory may hold a DEP-5
`licenses.txt`; `scripts/dep5.py` parses it (paragraphs, continuation lines).
The **last** `Files:` paragraph whose glob matches the mesh basename governs it
(DEP-5 semantics). A mesh matched by no `Files:` paragraph is governed by the
header paragraph's `License:`, which is the explicit package-level grant.

- Kept: governing License synopsis is CC BY-SA (3.0/4.0, unversioned), CC BY
  (3.0/4.0), CC0 or public domain.
- Dropped: GPL, dual "GPL and CC-BY-SA" statements (conservative), MIT,
  zlib, "Various", "NA", anything with "?", the ambiguous "CC-SA".
- Kept via the header grant (`license_source = header`): 15 meshes matched by
  no `Files:` paragraph. They are the original track meshes and props of
  mines, xr591, sandtrack and fortmagma (header `License: CC-BY-SA 3.0`) and
  lighthouse (`CC-BY-SA 4.0`). Those files' `Files:` paragraphs only carve out
  2018 additions (water, lava, start-sign and fence meshes by Benau, `*.xml`),
  so the header License is the package grant that covers the original
  meshes. The header paragraph has no `Copyright:` field, so the attribution
  credit for these rows is `Upstream-Name; Upstream-Contact`.
- Dropped: directories with no DEP-5 `licenses.txt` (82 meshes ≥ 16 KB:
  most of `library/`, plus introcutscene, minigolf, scotland, snowtuxpeak,
  hacienda, tutorial, featunlocked, gplose…; free-form `License.txt` files
  are not used).
- Out of scope: `karts/` (skinned SPMA karts) and `models/` (power-up items).

Realized at selection (226 meshes, before the build's drops): files-governed
166 × CC-BY-SA 4.0, 29 × CC BY-SA 3.0, 7 × CC-BY 4.0, 6 × CC-BY 3.0,
2 × CC BY 4.0+3.0, 1 × CC0; header-governed 12 × CC-BY-SA 3.0,
3 × CC-BY-SA 4.0. The `license_source` column (`files` / `header`) is carried
in `selection.tsv`, the index rows and `filtered/<id>/attribution.tsv`
(mesh, license, license_source, licenses.txt, Upstream-Name, credit), which
the build writes for every kept mesh, as CC BY / BY-SA attribution requires.

## Mesh parse (scripts/spm.py, matches sp_mesh_loader.cpp)

`"SP"`, version byte (`>>3 == 1`; type = byte & ~0x08: 0 SPMS unsupported,
1 SPMA skinned → excluded, else SPMN static), flag byte (bit0 normal, bit1
vertex colour, bit2 tangent), 24-byte bbox, u16 material count with u8-length
tex1/tex2 names, u16 object count → u16 buffer count → per buffer u32 vertex
count (≤ 65,535), u32 index count, u16 material id. Per vertex: 12 B position;
4 B normal if bit0; colour id byte (+3 B RGB unless id == 128) if bit1; if the
material has tex1: f16 U, f16 V (+4 B UV2 if tex2, +4 B tangent if bit2). Then
the indices: u16 if vertex count > 255, else u8. The parser must consume the file
exactly. Buffers without tex1 have no UVs and contribute nothing.

## Build policy (scripts/build.py; re-derived by scripts/verify.py)

- Keep U half words unchanged in file order, one `.bin` per mesh.
- Drops (recorded per mesh in `filtered/<id>/build_stats.json`): fewer than
  1,000 UV vertices (the per-sample floor; the 16,000-byte download prefilter
  cannot skip such a mesh because a UV vertex needs at least 16 bytes); any NaN/Inf half
  pattern; fewer than 32 distinct codes or a single code covering more than 80%
  of values (degenerate).
- Near-duplicate rule (replaces the earlier byte-identical-only rule): the
  meshes surviving the checks above are walked in descending U value count,
  then member name. Each candidate `a` is compared with every already-kept
  mesh `b` using U half-code counts `c` and lengths `n`. The exact integer
  overlap is `s = Σ_k min(c_a[k]·n_b, c_b[k]·n_a)` over shared codes; if
  `5·s ≥ 4·n_a·n_b` (normalized histogram overlap ≥ 0.80) for any kept `b`,
  `a` is dropped as `dropped_near_duplicate_u_stream`, with `duplicate_of`
  and `overlap = s/(n_a·n_b)` (6 places) in `build_stats.json`. This removes
  battle/CTF arena variants, LOD levels, instanced or copied props, the
  soccer variant of the Las Dunas arena track, and byte-identical shared
  meshes (overlap 1.0, e.g. `volcano_static.spm` in candela_city and
  arena_candela_city). verify.py re-implements it with its own code
  (sorted run-length lists and a two-pointer merge) and checks every
  `duplicate_of` / `overlap` record.
- Index rows carry `min`/`max` computed from the decoded half values, plus
  `distinct_codes`, `top_code_share`, sha256, source member, CRC-32 and license.

`verify.sh` re-runs the synthetic self-tests and re-derives the selection. It
then walks every mesh with an independent SPM walker and decodes binary16 with
`struct 'e'`, so it shares no code with the build's bit-level decoder. It
re-applies the same drop policy, requires byte identity and exact index fields,
and checks for stray files, the floors, the 1 GB cap and the manifest totals.

## Character and caveats

- U is stored natively as half; values are tiling coordinates (about −50..+70 on
  most large track meshes, up to −1243..1244 on lasdunasarena_track where the
  half grid is 0.5–1.0 wide; near [0, 1] on props) with heavy repetition of seam
  values (0.0, 1.0, …). Compressibility varies widely between meshes (probe:
  zlib 2.4× on cocoa_temple_track, 3.9× black_forest_track, ~116× on an
  instanced crystal mesh). This is one exporter and one quantity, so the spread
  is documented rather than split.
- `tracks/black_forest` ships many separate prop meshes, so it is the largest
  single contributor (see the realized build); this is the natural
  population of the release, not an artificial selection.
- V (the second coordinate) is the statistically symmetric sibling of U and is
  deliberately not emitted.
- All meshes come from one producer (the STK Blender SPM exporter);
  `library/` scenery and `tracks/` use the same SPM version-1 format and
  loader path.

## Realized build

build.sh / verify.sh / gate on the 226-mesh selection (2026-12-20):

- Decisions: 97 keep, 51 below 1,000 UV vertices, 52 degenerate (< 32
  distinct codes or top code > 80%), 14 near-duplicate U streams, 12 skinned
  SPMA (excluded).
- Output: 97 samples, 1,704,477 values, 3,408,954 bytes; values per sample
  min 1,004 / median 3,117 / max 139,208. No NaN/Inf half patterns.
  Global U range −1243.0..1244.0 (lasdunasarena_track).
- Kept by directory class: 74 tracks/, 23 library/. Largest contributors:
  black_forest 10, alien_signal 5, ancient_colosseum_labyrinth 5,
  gran_paradiso_island 4, ravenbridge_mansion 4; 48 directories in total.
- Kept by license: CC-BY-SA 4.0 68 (2 via header), CC-BY-SA 3.0 21
  (4 via header), CC-BY 3.0 3, CC-BY 4.0 2, "CC BY 4.0 and CC BY 3.0" 2,
  CC0 1. license_source: files 91, header 6.
- Header-licensed meshes (15 selected): kept fortmagma_track, sandtrack_track,
  mines_track, xr591_track, lighthouse_track, lighthouse/buoy; 7 below the
  vertex floor, 2 degenerate (mines/crystal_glow, xr591/robot_high).
- Near-duplicate drops (candidate → kept, overlap): carousel horseB → horseA
  1.0; black_forest bookshelf_b, monestary_wall_broken_b → _a 1.0,
  monestery_wall_b → _a 0.879; candela_city/volcano_static →
  arena_candela_city/volcano_static 1.0; oasis background_palms_3 → _1 1.0;
  alien_signal antenna_grid_ctf 0.998, dish_ctf 0.902, holder_battle 0.990;
  overworld tree_2_LOD150 → LOD50 0.965; pumpkin_park rollerCoasterTrain_b/_c
  → _a 0.915; lasdunassoccer_track → lasdunasarena_track 0.820;
  stklib_aztecHouse_a_main_high → oasis/background_houses 0.874.
- attribution.tsv: 97 rows, none with empty credit.

Nearest accepted family: `polyhaven_gltf_mesh_normal_texcoord_f32`
(`vertex_texcoord0_f32`: photoscanned glTF assets at float32). This recipe
is the native IEEE-half UV encoding of hand-modelled game geometry.

## Files

- `download.sh`, `build.sh`, `verify.sh`: protocol scripts (support
  `DATA_DIR`, logs under `$DATA_DIR/logs/<id>/`).
- `scripts/stkzip.py`: pinned zip geometry, central directory parse,
  local-header extraction, CRC checks.
- `scripts/dep5.py`: DEP-5 parser and license classifier.
- `scripts/mesh_selection.py`: deterministic selection.
- `scripts/spm.py`: SPM parser, synthetic writer, bit-level binary16 decode.
- `scripts/selftest.py`, `scripts/build.py`, `scripts/verify.py`.
