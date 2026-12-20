# SuperTuxKart SPM track-mesh texture coordinate U (IEEE binary16): development report

## Outcome

Accepted `supertuxkart_spm_track_mesh_texcoord_u_f16` after one repair cycle.

The recipe collects the native IEEE half-float first-UV-set texture coordinate **U** of every UV-bearing vertex in the compiled static (`SPMN`) track and scenery meshes of the SuperTuxKart 1.5 asset release. Each sample is one `.spm` mesh file. The only other texture-coordinate family is Poly Haven's float32 `TEXCOORD_0` (`polyhaven_gltf_mesh_normal_texcoord_f32`, downstream `vertex_texcoord0_f32`), which comes from photoscanned glTF assets. This family is the half-float UV encoding of hand-modelled game geometry, written natively by the STK Blender SPM exporter. It is the first texture-coordinate family at 16 bits, which makes it new content in a known modality, not a new modality.

The repair cycle made two changes:
1. A near-duplicate rule based on U-histogram overlap of at least 0.80, which removes arena/CTF variants, LOD copies, instanced props and the soccer variant of Las Dunas.
2. Admission of meshes covered by the DEP-5 header package grant: the mines, xr591, sandtrack, fortmagma and lighthouse originals.

## Source and rights

- Source: `https://github.com/supertuxkart/stk-assets-mobile/releases/download/1.5/stk-assets.zip`, release tag `1.5`, commit `4fbdf817a60ef49717cadd436173003bdbaa82f8`. The zip is 228,773,938 bytes with 4,559 entries.
- Pinning: the central directory and EOCD (474,200 bytes) have sha256 `55c43d09d958a3c11a6082ede47318488f7e40e4c993fb93a7fe8ae3d925a710`. That pins every member's offset, sizes and CRC-32.
- Access: anonymous HTTP range GETs fetch the central directory, the 139 `licenses.txt` members and the 226 selected meshes (33.1 MB compressed). The whole zip is never downloaded.
- Format reference: `stk-code/src/graphics/sp_mesh_loader.cpp` at `d9801c670f13b46e3d522c476ba5550123b03eff`.
- Licenses: there is no global license. Each asset directory carries a Debian DEP-5 `licenses.txt`. A mesh's license is the last matching `Files:` paragraph, or else the header `License:` package grant. A mesh is kept only if that license is CC BY-SA, CC BY, CC0 or public domain. GPL and dual GPL/CC statements, `Various`, `NA`, `?` and `CC-SA` are rejected, and so are directories without a DEP-5 file (82 meshes).
- Kept by license: CC-BY-SA 4.0 68 (2 via header), CC-BY-SA 3.0 21 (4 via header), CC-BY 3.0 3, CC-BY 4.0 2, CC BY 4.0+3.0 2, CC0 1. `filtered/<id>/attribution.tsv` has one credit row per kept mesh.

## Shape and conversion

- Natural record: one compiled static `.spm` mesh file.
- Parse (pure stdlib, following `sp_mesh_loader.cpp`): `SP` magic; version byte (`>>3 == 1`, type `& ~0x08`); flags (normal, vertex colour, tangent); 24-byte bbox; material table with u8-length tex1/tex2 names; objects, then buffers with u32 vertex count, u32 index count and u16 material id.
- Per-vertex layout: 12 B position, then a 4 B normal, then a colour id byte (+3 B unless 128), then for tex1 materials f16 U and f16 V (+4 B UV2, +4 B tangent). Indices follow as u16 when the vertex count is above 255, else u8. The parser must consume the file exactly.
- Emitted values: the U half word of every vertex in a tex1 buffer, in file order, unchanged (no widening or rescaling). Buffers without a tex1 material carry no UVs and contribute nothing.
- V is not emitted, because it would be a sibling clone of U.
- Drops are recorded per mesh in `build_stats.json` and re-derived independently by `verify.py`:
  - fewer than 1,000 UV vertices;
  - any NaN or Inf half pattern;
  - fewer than 32 distinct codes, or one code above 80% (degenerate);
  - near-duplicate: after the other checks, meshes are walked in descending U length, then member name. A mesh is dropped when the exact-integer normalized histogram overlap against an already-kept mesh is at least 0.80.

## Accepted output

| item | value |
|---|---|
| selected meshes | 226 (files-governed 211, header-governed 15) |
| kept | 97 |
| dropped: fewer than 1,000 UV vertices | 51 |
| dropped: degenerate | 52 |
| dropped: near-duplicate U stream | 14 |
| excluded: skinned SPMA | 12 |
| primary series | `texcoord_u_f16` (float, 16-bit, `float_format = ieee754`, little-endian) |
| primary values | 1,704,477 |
| primary bytes | 3,408,954 |
| values per sample | min 1,004 / median 3,117 / max 139,208 |
| global U range | -1243.0 .. 1244.0 (lasdunasarena_track) |
| directories | 48 (74 tracks/ meshes, 23 library/ meshes); largest black_forest with 10 |

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 97 samples, 1,704,477 values, 3,408,954 bytes, median 3,117.
- **verify.sh:** I ran it myself and it passed. It re-derived every status and duplicate record and found the bytes identical.
- **Third parser:** I wrote a third SPM parser in `/tmp`. It reproduces all 97 samples byte for byte, and every vertex position falls inside its mesh's declared bbox, so the per-vertex offsets are right.
- **Float format:** the values are IEEE half, not bfloat16. 0x3C00 = 1.0 makes up 4.74% of values and 0x0000 makes up 4.98%. Exponents peak at 14 and run 0..25; none is 31.
- **Rights:** I read the header-grant `licenses.txt` files (mines, xr591, sandtrack, fortmagma: `License: CC-BY-SA 3.0`; lighthouse: `CC-BY-SA 4.0`). Their `Files:` paragraphs only carve out the 2018 Benau additions. My own fnmatch DEP-5 pass gives the same license as the recipe for all 97 kept meshes. No credentials; anonymous GitHub release access only.
- **Redundancy:** after the repair, lzma on all samples concatenated saves 7.1%, down from 16%. The closest leftover pairs are the autumnTree LOD sets (overlap 0.57-0.77, lzma explains only 14-38%) and arena_candela_city vs candela_city (overlap 0.73, lzma explains 66%, 3.5% of values). All are below the fixed 0.80 rule.
- **Novelty:** `novelty.py --terms` finds no supertuxkart or stk-assets hit outside this recipe, and the breadth keys return 0/0/0. `novelty.py --url` crashed on an unrelated recipe URL ('Invalid IPv6 URL'), so I grepped every manifest and the registry for the host by hand. No 16-bit texture-coordinate family exists locally or downstream.
- **Strict v2:** OK. Nearest family is `tr_train:har_total_acc` at fdist 0.354; transformer gap -4.96%. No redundant, sibling, fill or interleave warnings.
