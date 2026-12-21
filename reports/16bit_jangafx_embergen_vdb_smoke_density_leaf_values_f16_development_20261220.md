# EmberGen GroundExplosion OpenVDB smoke-density float16: development report

## Outcome

`jangafx_embergen_vdb_smoke_density_leaf_values_f16` is accepted. It holds the smoke-density voxels of JangaFX EmberGen's free CC0 "Ground Explosion" VDB animation. Each sample is one simulation frame: all leaf-node 8×8×8 brick buffers of the frame's OpenVDB `density` grid, copied unchanged as the native IEEE binary16 words EmberGen wrote.

On novelty:
- This is the corpus's first sparse OpenVDB volume and its first 16-bit simulated fluid field.
- Dense simulated 3D fluid density already exists at 32 bits (`the_well_rayleigh_taylor_3d_density_f32`, `pdebench_2d_cfd_turb_m1_density_f32`). Novelty is therefore labelled `new_source`, not `new_modality`.
- Strict v2 measured STRONG. The nearest family is `mibi_czt_spect_volume_i16` (fdist 0.471, d_bf 0.31, c_top3 0.34). The best depth-3 OpenZL ratio is 2.11 via `zl.sparse_num`, and gap_pct is 1.34.

## Source and rights

- Landing page: https://jangafx.com/software/embergen/download/free-vdb-animations. It says: "These free VDB simulations are licensed as CC0 (Public Domain) so you are free to use them however you want!" It links this exact MediaFire quick key.
- Object: `GroundExplosionVDB.zip`, MediaFire quick key `vm64xg0vta64qgl`, uploaded 2022-04-13. It is 694,118,838 bytes with SHA-256 `47c2c1d352b3c0dce31e462d09ede9f8bc95b5333ca9764564073b02113dc7b9`, according to the anonymous `get_info` API (public, no password).
- Central directory: 206 entries, 29,572 bytes, SHA-256 `22c98fa0198a5b0c02e1480db2b1827e35cb1a1c6852f6e01c83e60bb1c0ef4e`.
- In-zip license: `README.txt` ("…we've licensed them under CC0 - Public Domain…") and `LICENSE.txt` (CC0 1.0 legal text) are fetched and checked by `download.sh`.
- License: CC0-1.0, covering the VDB files themselves.

## Shape and conversion

- Natural record: one EmberGen-exported `.vdb` file, i.e. one simulation timestep. One sample per frame.
- Selection:
  - Frames 0010–0174 in steps of 4, 42 frames pinned in `scripts/members.tsv` (name, CRC32, sizes, exact byte range).
  - This skips the near-empty ignition frames 0–9 and the dissipation frames 175–199; frames 188–199 are empty 1.7 KB files.
- Fetch: `download.sh` range-fetches each member, then inflates it and checks it against its CRC32. The whole 694 MB zip is never downloaded.
- Decode: `scripts/vdb_half.py`, a pure-stdlib OpenVDB reader.
  - Accepted encoding: file v224, `Tree_float_5_4_3_HalfFloat`, compression flags 0, `is_saved_as_half_float`, every per-node metadata byte = 6. Anything else fails.
  - Per-frame checks:
    - topology ends exactly at `block_pos`
    - `block_pos + leaves×1089 = end_pos`
    - buffer masks equal topology masks
    - leaf-active voxels + active InternalNode<4> tile voxels = `file_voxel_count`
    - active bbox equals `file_bbox_min/max`
- Emitted: the 512 binary16 values of every leaf, in file order (leaves in tree order, z fastest inside a brick).
- Not emitted:
  - leaf masks and metadata bytes
  - the `flames` grid
  - root and internal tile arrays, including the 543,744 voxels of pruned constant active 8³ tiles in frames 0154–0174 (5–450 tiles per frame, values 0.002–0.011). These are stored as single tile values, so emitting them would need a dense re-expansion.
- Missing values: OpenVDB has none. Inactive voxels inside leaves hold the stored background 0.0 and are kept. Non-finite or negative values are fatal.

## Accepted output

- Samples: 42 (one primary series, `embergen_ground_explosion_density_f16`)
- Primary values: 123,761,664
- Primary bytes: 247,523,328
- Min / median / max sample: 468,480 / 3,029,760 (gate) or 3,092,480 (verify, upper middle) / 4,554,752 values
- Leaf-active voxels: 75,091,811. Pruned active-tile voxels not emitted: 543,744.
- Value range: 0 to 1.74609375. Smallest positive value: 0.0020008 in every frame, the export cutoff.
- Per-frame maximum: 1.16–1.27 (frames 10–18), peak 1.746 (frame 78), decaying to 0.0234 (frame 174)
- Zeros per frame: 33–65%. Distinct half values per frame: 3,418–9,627.
- Download: 171,784,954 range bytes, inflating to 329,584,007 bytes of VDB
- Aggregate SHA-256 of samples in index order: `fd9d3688beed4169e4e7327ac9a2b00d7dc74538d321912ccaa73ee618179418`

Documentation nit, not blocking: the README states "42 samples of 1.3–4.6 M values each" and calls the explosion's range "0–0.8". The realized figures are 0.47–4.55 M values per sample (frames 0010–0026 are below 1.3 M) and 0–1.746. The manifest's machine-readable totals and range are correct.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings. I reran `verify.sh` myself: PASS. It re-derives every sample by fixed-stride slicing of the buffer block, independent of the tree walk, and byte-compares.
- **Float format:** I inspected 5 frames with `array('H')` and `struct '<e'`. Exponent fields are 6–15 only, with no subnormals and no sign bits; the same bits read as bfloat16 give about 1e-23. `float_format = ieee754` is confirmed in manifest and index.
- **Zeros are background:** zeros + active voxels = value count exactly, and inactive-but-nonzero = 0, so the zeros are stored background, not padding.
- **Duplication:** no leaf buffer is repeated across frames (1 shared buffer between frames 70 and 74). lzma with a 32 MB dictionary on frames 74+78 together saves -0.02%, so frames are not near-duplicates.
- **Spatial sanity:** bboxes sit inside the 287×287×319 domain, starting at z = 0.
- **Rights:** I read `landing.html`, `README.txt`, `LICENSE.txt` and `get_info.json` from the download directory myself. No credentials are in the scripts. The download log redacts the expiring MediaFire token incorrectly (the token prefix is printed before the `<token>` placeholder). That is cosmetic: the log is gitignored and the token is anonymous and expiring.
- **Novelty:** `novelty.py --url/--terms` (through a /tmp wrapper; the stock tool crashes on another recipe's malformed URL), `--vocabulary` and `--type/--instrument/--archive`. The only hits are the candidate itself. sim_fluid_field exists only at f32/f64.
- **Homogeneity:** one quantity, one sim, one solver version (0.7.5.7 enforced), one encoding and voxel size. Value-scale decay is within-simulation evolution, not mixed regimes.
