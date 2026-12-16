# RCSB VolumeServer X-ray 2Fo-Fc / Fo-Fc density maps (uint8) development

## Outcome

Accepted `rcsb_volserver_xray_2fofc_density_u8`. It holds full-unit-cell crystallographic electron-density maps for 120 PDB X-ray entries, as served by the RCSB PDB Mol* VolumeServer at `maps.rcsb.org` (version 0.9.8). Each entry contributes one 3-D uint8 volume to each of two primary series:

- `xray_2fofc_density_codes_u8`: 2mFo-DFc model-phased density. It is positively skewed, with atom peaks over a solvent plateau.
- `xray_fofc_difference_density_codes_u8`: mFo-DFc difference density. It is a centred residual with sparse peaks.

This is the first real-space crystallographic density family at any width. Related corpus material differs:
- `wwpdb_structure_factors_f32` holds reciprocal-space reflection lists.
- The IRRMC and MicroED recipes hold raw detector diffraction frames.
- `hf_cycpeptmpdb_xtb_electron_density_f32` holds gas-phase quantum-chemistry densities of small peptides.
- `emdb_cryoem_density_maps_f32` is blocked on rights.

## Source and rights

- API: `https://maps.rcsb.org/x-ray/{pdb_id}/cell?detail=6`. `download.sh` pins VolumeServer 0.9.8 through `openapi.json` and the SERVER block of every response.
- Entry list: RCSB Search API (X-RAY DIFFRACTION, resolution_combined 1.5–2.5 Å, has_released_experimental_data Y, initial_release_date ≤ 2026-11-30), which gave 132,677 entries on 2026-12-16. `random.Random(20261216).sample(sorted_ids, 260)` draws the candidates. In draw order, the recipe keeps the first 120 that have a rate-1 level with at most 3,000,000 voxels, float32 values, channels `[2Fo-Fc, Fo-Fc]` and the full cell. 54 of the first 174 drawn exceeded the voxel cap.
- License: CC0-1.0. The RCSB usage policy says: "data files contained in the PDB archive are available under the CC0 1.0 Universal (CC0 1.0) Public Domain Dedication. All data provided by RCSB PDB programmatic APIs are available under the same license." The RCSB web-API overview lists "VolumeServer API is a service for accessing subsets of volumetric data" among the rcsb.org APIs and links it to `//maps.rcsb.org/`. `download.sh` re-checks both pages. The PDBe mirror (EMBL-EBI terms) is not used.
- Pins: entries.tsv fixes, per entry, the space group, cell, axis order, rate-1 sample counts and the exact header min/max/mean/sigma of both maps. It also fixes the sha256 of each map's uint8 code payload, so all 240 pins are filled. Responses embed a request GUID and timestamp, so the payload is hashed rather than the whole response. If RCSB recomputes a map, the download fails instead of drifting.

## Shape and conversion

- One natural record is one entry's full unit-cell box at sampling rate 1, as stored by the server (origin 0, dimensions 1). It contains exact space-group symmetry copies.
- A pure-stdlib MessagePack/BinaryCIF decoder takes `_volume_data_3d.values`. Its encoding chain must be exactly `[IntervalQuantization numSteps=255 srcType=32, ByteArray type=4]`. The ByteArray bytes are written unchanged as raw uint8: no dequantization, re-quantization or remap.
- The series are declared `derived_operational_numeric`. The canonical map is float32, and these codes are the server's machine-facing wire quantization, consumed directly by Mol*/RCSB viewers. Dequantize with rho = min + q·(max − min)/254.
- Layout: server order, `sample_count[0]` fastest, index = i0 + n0·(i1 + n1·i2), with sample axis k = crystal axis `axis_order[k]`. Two axis orders occur: 1,0,2 (74 entries) and 2,0,1 (46).
- The index records per sample: rho min/max/mean/sigma, num_steps, sample_rate, axis order, sample counts, space group, cell and server version.

## Accepted output

| Series | Samples | Values = bytes | Min | Median | Max | Aggregate SHA-256 |
|---|---|---|---|---|---|---|
| `xray_2fofc_density_codes_u8` | 120 | 177,941,144 | 122,880 | 1,492,992 | 2,973,696 | `407792c902bb34a1de3eadcacc1961090c363251aaa835bdcc4ea04c12b74c5d` |
| `xray_fofc_difference_density_codes_u8` | 120 | 177,941,144 | 122,880 | 1,492,992 | 2,973,696 | `579d4170de2aaa183f6d8636d01b13d4b25a131a8e54a0793b4ce4b8befc6c6e` |

- Total primary: 355,882,288 bytes, from a 357,047,368-byte download.
- Space groups: 24 distinct, led by P2₁2₁2₁ ×41, P2₁ ×24, C2 ×9, P1 ×8, P4₁2₁2 ×7 and P3₁21 ×6.
- Strict v2 verdict OK:
  - 2Fo-Fc: best_bf 2.22, nearest fdist 0.283.
  - Fo-Fc: best_bf 1.90, nearest fdist 0.240.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` PASS, no warnings. `verify.sh`, run by me: "verify ok", 130 P2₁2₁2₁/P2₁ symmetry checks passed.
- `build.sh` uses only local files (entries.tsv, cached `.bcif` responses, ledger) and runs a synthetic decoder self-test first.
- Independent byte check: searching for the msgpack `0xC6`+length header found each of 15 spot-checked samples as the exact bin32 payload in its raw response, without using the recipe's decoder.
- Bytes, 16 samples:
  - All codes lie in 0..254; 141–247 distinct codes; mode share 2–6%; entropy 5.3–6.6 bits.
  - The mean code equals the dequantized zero point −min/((max−min)/254) in every sample, which confirms the /254 convention. (The card's /255 was wrong; the recipe is right.)
  - 2Fo-Fc: zero code 33–96. Fo-Fc: zero code 99–142.
  - All 240 sha256 values are unique, and no two 2Fo-Fc samples share a 4 KB prefix.
- Layout, my own code: the P2₁ screw (sg 4) and C2 centering (sg 5) give mean |Δ| = 0.00 under the documented layout and 14.7–33.7 under the reversed one. verify.sh does not cover C2, so this goes beyond its checks.
- Selection: offline, the seeded draw reproduces `drawn.txt`, and the 3,000,000-voxel filter reproduces `entries.tsv` exactly.
- Rights: I read both downloaded pages and confirmed the CC0 programmatic-API sentence and the VolumeServer → maps.rcsb.org listing.
- Novelty: `novelty.py` URL, term, type, instrument, archive and vocabulary queries found no real-space crystallographic map at any width, locally or downstream.
- Known cosmetic defect, for a follow-up: author-time `discover.sh` defaults to `MAX_VOXELS=4000000`. That default selects a different list (33 excluded, max 3,981,312 voxels). Rerunning discovery needs `MAX_VOXELS=3000000`, which matches the README, the manifest and the pinned entries. This does not affect download, build or verify.
- Inherent features, accepted as natural: full-cell records contain 2–16 exact symmetry copies of the asymmetric unit, and the voxel cap biases selection toward smaller unit cells. Both are documented in the README.
