# The Well Rayleigh-Taylor (At = 0.25) 3-D density float32 development

## Outcome

Accepted `the_well_rayleigh_taylor_3d_density_f32`. The recipe produces 45 native little-endian float32 cubes of the non-dimensional density of miscible two-fluid Rayleigh-Taylor turbulence. Each cube is one saved 128 × 128 × 128 snapshot.

The source is the TurMix3D direct numerical simulation (DNS), republished by Polymathic AI as part of The Well. This is the fourth The Well recipe. The other three carry different quantities and geometries:
- 2-D acoustic pressure in mazes
- 2-D Gray-Scott concentration
- log-spherical GRMHD density

This one is a 3-D, wall-bounded field with two levels: pure-fluid plateaus at 0.6 and 1.0 carrying ulp-level noise, and a continuous turbulent mixing zone between them. zlsim measured breadth OK (nearest family 0.0683 away, `empiar_10017_falcon_integrated_micrograph_f32`). No Rayleigh-Taylor or two-fluid mixing material exists locally, in the registry, or downstream.

## Source and rights

- Source: Hugging Face `polymathic-ai/rayleigh_taylor_instability`, pinned at revision `75166ae3304f95747519ce35c2e03c0c295a2691`. The repository is ungated and public.
- File: `data/train/rayleigh_taylor_instability_At_25.hdf5`, 35,953,573,888 bytes.
  - LFS sha256 `dc258ba2f079e1c11ef67b58f17547dd8131c72338754d290aaaae65a224ea6a`
  - xet hash `cb5cb95d9816d016fae0a51aceedf98185d60c649fdb2baaf683646453703910`
  - Every HTTP 206 range response must carry one of these identities.
- License: CC BY 4.0, from three sources that download.sh re-checks live:
  - the YAML front matter of the dataset card at the pinned revision (card SHA-256 `5785965183aa3815c69548068b826fccf3095dc3ebdedc2f004cdcc75eefe158`, pinned)
  - the HF API `cardData.license`
  - the HF API tag `license:cc-by-4.0`
- Citation: The Well (arXiv:2412.00568) and Cabot & Cook 2006, as the card requests.

## Shape and conversion

- **Natural record:** one saved timestep `/t0_fields/density[traj, t, :, :, :]`, 128³ = 2,097,152 values (8,388,608 bytes), C order with axes (x, y, z) and z fastest. z is the vertical, wall-bounded axis.
- **HDF5 layout:** the dataset is (9, 119, 128, 128, 128) IEEE F32LE, contiguous (layout class 1), with no filters, at address 16,777,216 and size 8,984,199,168.
  - These values are re-derived by a pure-stdlib HDF5 reader in download, build and verify. The reader is the accepted The Well `well_h5.py`.
  - Each cube is the byte range at `addr + (traj*119 + t)*8,388,608` and is written unchanged.
- **Selection:**
  - At = 0.25 only. Other Atwood numbers put the light plateau at 0.882, 0.778, 0.333 or 0.143, a different two-level lattice.
  - Density only; velocity would be a separate family.
  - Train split only, all 9 trajectories.
  - Saved steps t = 86, 94, 102, 110, 118 (sim time 43.0 to 59.0 of 0 to 59). Earlier frames are nearly two-valued thin interfaces.
- **Floors (fatal in build and verify):**
  - values in [0.59, 1.01]
  - mixing fraction ≥ 0.45, where the mixing fraction is the share of voxels farther than 1e-5 from both 0.6 and 1.0
  - modal bit pattern ≤ 35% of voxels
  - ≥ 10% distinct values
  - no duplicate cubes
- **Card discrepancy:** the card says "60 time-steps", but `/dimensions/time` has 119 entries from 0 to 59.0. The recipe asserts the stored 119.

## Accepted output

- Primary samples: 45 (9 trajectories × 5 saved steps)
- Primary values: 94,371,840
- Primary bytes: 377,487,360
- Sample size: 2,097,152 values for every sample
- Fetched: 377,555,296 bytes (cubes plus 67,936 bytes of HDF5 metadata) of a 35,953,573,888-byte file
- Global range: 0.5999945 to 1.0000033. Every cube has mean ≈ 0.800.
- Mixing fraction: min 0.603 (traj 6, t = 86), median 0.914, max 0.9998
- Distinct values per cube: min 993,549, median 1,544,557, max 1,727,982
- Modal-value count per cube: max 328,272 (15.7%), median 39,535 (1.9%), min 12
- Per-cube std: 0.0577 to 0.1671 (median 0.1364)
- Aggregate SHA-256: `4ce5b64d622f96639434a3154a1fd374fe6701ad93509bb9b9dd7183e3d859d5`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I re-ran `verify.sh` successfully (verify_ok, same aggregate SHA-256).
- **Build is local:** build.sh reads only `sources.tsv` and local downloads, and runs a synthetic-HDF5 self-test. The build log shows every self-test case `ok`.
- **Independent layout check on the raw header bytes:**
  - The u64 pair (16,777,216, 8,984,199,168) is at head.bin offset 12,442.
  - The dataspace (9, 119, 128, 128, 128) is at offset 12,304.
  - The velocity layout (9,000,976,384, 26,952,597,504) is at offset 14,114.
  - The 119-entry time vector is at dims.bin offset 384, from 0.0 to 59.0, with t86 = 43.003.
  - The traj 0, t = 86 offset 738,197,504 matches the index.
- **Orientation:**
  - At t = 86 the horizontal-mean z profile rises monotonically from 0.603 to 1.000, so the heavy fluid is on top.
  - x-planes 0 and 127 differ by 0.0116, the same as neighbouring planes (0.0121), against 0.062 at x = 64, so x is periodic. z-planes 0 and 127 differ by 0.397, as expected across walls.
  - The late cubes show the physical overturn: traj 3 at t = 118 is about 0.84 at the bottom and 0.73 at the top.
- **Distributions:**
  - Quantiles of all 45 cubes are consistent with the claims.
  - The plateaus spread over many bit patterns, for example 1.0000005, 1.0000007 and 0.6000004.
  - No fill value: the driver listed no fill warnings, and the modal share is at most 15.7%.
  - Identical-voxel share between consecutive saved steps is at most 0.207. Mean absolute differences are 0.033 to 0.113.
  - Byte-lane entropies are 7.80/7.75/6.45/0.00. The constant top byte (0x3F) is inherent to values in [0.5, 2), and the source natively stores float32.
- **Rights:** I read the pinned card front matter and the revision JSON myself: license, ungated and not private all confirmed. No credentials appear in any script.
- **Novelty:** `novelty.py` term and URL search, `--vocabulary` and `--type/--instrument/--archive`. The only same-archive families are other The Well quantities, and no instrument-line match exists. The 2026-09-10 `the_well_mhd64_trajectories_f32` rejection rested on a missing license and a pre-zlsim layout argument. Neither applies here: this repository is CC BY 4.0, and breadth is now measured on bytes.
- **Homogeneity:** one quantity, one Atwood number, one solver, one grid, one boundary setup and one split.
- **Volume:** 45 samples with 9 of 9 train trajectories used; ~377 MB at a kept ratio of about 1.0. The 4 valid/test At_25 trajectories are a possible later widening but are not needed.
