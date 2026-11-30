# The Well acoustic scattering (maze) pressure float32 development

## Outcome

Accepted `the_well_acoustic_scattering_maze_pressure_f32`. It holds native float32 acoustic pressure frames from The Well (Polymathic AI) `acoustic_scattering_maze`, pinned at revision `8df383a3223f40f7ce66fe77b4ff4d7006dbc272`.

This is the third The Well family in the corpus. It is distinct from the accepted `the_well_post_neutron_star_merger_density_f32` (GRMHD density on a log-spherical grid) and `the_well_gray_scott_reaction_diffusion_b_f32` (128×128 Turing-pattern concentration):
- It comes from a different PDE (2-D variable-coefficient linear acoustics), a different dataset and a different quantity.
- The fields are different in character: sharp O(1) wavefronts and interference in the maze corridors, next to an exponentially decaying wall interior that reaches the float32 subnormal range.

Measured breadth (zlsim) is OK, with the nearest family `downstream:h1_pds_t._0` at 0.0896. This is a `new_quantity`: simulated PDE fields at f32 already exist, but no acoustic or wave-equation field does.

## Source and rights

- Source: Hugging Face dataset `polymathic-ai/acoustic_scattering_maze`, ungated, at revision `8df383a3`. It has 20 HDF5 chunks of 15,980,298,240 bytes each, with 100 trajectories per chunk.
- Used: train chunks 0, 3, 6, 9 and 12. The LFS sha256 and xet hash of each are pinned in `sources.tsv`, and every range response must carry one of them.
- License: CC BY 4.0. The pinned dataset card (`README.md`, SHA-256 `b5e1bb11…79024eae`, 5,397 bytes) declares `license: cc-by-4.0` in its YAML front matter. The API reports `cardData.license = cc-by-4.0` and the tag `license:cc-by-4.0`. download.sh re-checks all three live.
- Attribution: The Well (arXiv:2412.00568) and Clawpack (Mandli et al. 2016).

## Shape and conversion

Each natural record is one saved time step of one simulation's pressure field. It is `/t0_fields/pressure[traj, t, :, :]`: 256 × 256 = 65,536 float32 values, or 262,144 bytes.

How the frames are located:
- A stdlib HDF5 reader, reused from the Gray-Scott recipe and self-tested on a synthetic file, parses two small metadata ranges from each chunk.
- It asserts shape (100, 202, 256, 256), IEEE F32LE, contiguous storage at byte 50,331,648, no filters, no storage overlap, `t = 4i/201` and n_trajectories = 100.
- Frames are fetched as exact HTTP 206 ranges at `pressure_address + (traj*202 + t)*262144` and written unchanged.

Selection:
- Trajectories 0, 4, …, 96 in each chunk (125 in total).
- Five steps per trajectory, `t = 70 + 26m + 6(r mod 4)`. That gives 20 distinct steps from 70 to 192. Early steps, where most of the field is still flat zero, are skipped.
- A per-frame scope rule (at most 50% of cells exactly ±0) drops 21 of the 625 fetched frames. All of them are early steps in slowly filling mazes, and verify re-derives each drop.
- The density maps are fetched for QA statistics only and are never emitted.

## Accepted output

- Samples: 604 (chunk 0: 122, 3: 119, 6: 124, 9: 120, 12: 119), from 125 trajectories over 20 distinct steps
- Primary values: 39,583,744; primary bytes: 158,334,976; 65,536 values per sample
- Global range: -2.620 to 1.903; per-sample RMS (min / median / max): 0.027 / 0.111 / 0.344
- Exact-zero fraction per sample: 0.0003 / 0.135 / 0.493; largest single bit-pattern count 27,455 of 65,536
- Distinct values per sample: 29,388 / 56,054 / 65,503; subnormals per sample: 86 / 2,024 / 15,092
- Download: 197.2 MB of range slices, including 32.8 MB of density maps used for QA only
- Aggregate SHA-256: `34496e0992a682a2307f680a2666132aa18cc481f20f577f0e39ec162c192b35`

## Judge checks

- `gate.py`: PASS with no warnings (values=39,583,744, bytes=158,334,976, samples=604, median 65,536).
- `verify.sh`, run by the judge: verify_ok. It reproduces the aggregate SHA-256 above. build.sh uses local downloads only, the scripts make no network calls, and no script contains credentials.
- Rights: opened the downloaded pinned card myself; its SHA-256 matches and its front matter has `license: cc-by-4.0`. revision.json shows private=False, gated=False and the license tag.
- Bytes (struct decode of random samples):
  - Frames are spatially coherent: mean neighbour |Δ| is 5–10x below shuffled values, and an ASCII map shows corridors and walls.
  - Against each trajectory's own density map, cells deep inside walls have |p| of at most about 1.8e-2, while path and edge cells reach 0.17–0.35. This confirms the trajectory and step offsets.
  - The two density levels are exactly 3.0 and 1000003.0.
  - Exponents span from subnormal to 125, so the 32-bit width is honest and not widened.
- Duplicates: 604 distinct hashes. Frames 26 steps apart are uncorrelated. 117 of the 125 mazes are distinct, and frames from the 8 repeated mazes at the same step are uncorrelated (|r| < 0.07).
- Fill: the exact-zero mode (at most 42% of a frame, zlsim mode share 0.275) consists of unreached cells and sealed maze pockets, i.e. genuine simulation output.
- Novelty: `novelty.py` finds no acoustic or clawpack material locally, in the registry, in the ledger or downstream. Type and instrument queries return 0 families; the archive overlap is only the two different The Well families.
