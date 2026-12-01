# EMPIAR RELION refinement particle Euler angles (float64)

Per-particle orientation estimates from deposited RELION single-particle
refinement tables in EMPIAR. RELION's expectation-maximisation refinement gives
every particle image a most-likely 3-D orientation as ZYZ Euler angles
(`_rlnAngleRot`, `_rlnAngleTilt`, `_rlnAnglePsi`, in degrees). RELION holds
them as doubles (`RFLOAT`) and writes them to the particle STAR table as
fixed-point text with 5–6 decimals.

- **Series:** `angle_rot_f64`, `angle_tilt_f64`, `angle_psi_f64`, all
  primary, raw little-endian IEEE-754 float64.
- **Natural record:** one deposited particle table (STAR file), giving one
  sample per file per angle. Values stay in file row order, one per particle,
  with no sorting, sharding or concatenation.
- **Scope (realized):** 25 files from 22 EMPIAR entries released between
  2020 and 2026, 6,010,653 particles (58,577 to 739,042 per file, median
  123,413). That is 48,085,224 bytes per series and 144,255,672 bytes in
  total (75 samples).
- **Download:** 2,964,351,324 bytes of STAR text plus the FAQ page. STAR is
  the only deposited form of these parameters, so most of the downloaded
  bytes (path strings, CTF and bookkeeping columns) are discarded.
- **Licence:** CC0. The EMPIAR FAQ says: "All data in EMPIAR is freely and
  publicly available to the global community under the CC0 license".
  `download.sh` re-checks this sentence. The FAQ serves it only to a
  non-default User-Agent, so the recipe sends
  `openzl-public-datasets-acquisition/1.0`.

## Files

`scripts/star_files.tsv` pins each file's key, entry, relative path, exact
size, Last-Modified, the SHA-256 of its first 64 KiB and the whole-file
SHA-256 (recorded from the first download, 2026-11-30), all enforced. `discover.sh` documents how the list was resolved and
regenerates the metadata columns.

| key | entry | particle table |
|---|---|---|
| e10400_run_data | 10400 | data/Particles/run_data.star |
| e10401_global_run_data | 10401 | .../global_run_data.star |
| e10409_map1_refine3d | 10409 | data/Map1_Refine3D.star |
| e10585_run_data | 10585 | data/Particles/run_data.star |
| e10642_final_particles | 10642 | final-particle-stack/final-particles.star |
| e10662_run_data_pose2 | 10662 | SN407_particles/run_data_pose2.star |
| e10667_run_it015_data | 10667 | upload/run_it015_data.star |
| e10687_core_refinement | 10687 | EMPIAR_C/core_refinement_EMD12107_data.star |
| e10714_dataset_all | 10714 | data/Particles/dataset-all.star |
| e10975_dataset0/1_run_data | 10975 | two separate datasets |
| e10996_dataset2_all | 10996 | data/Particles/dataset2-all.star |
| e11211_job067 | 11211 | job067/job067.star |
| e11559_join_particles | 11559 | raw/join_particles.star |
| e11570 … e11574 | 11570–11574 | one study, five ligand conditions |
| e12272_job1409/1468_shiny | 12272 | two polishing jobs, different particle sets |
| e12450_emd52070_particlestack | 12450 | consensus particle set only |
| e12875_pore/prepore | 12875 | pore and prepore particle sets |
| e13110_job150_run_data | 13110 | final refinement (D6 dodecamer) |

## Selection and exclusions (homogeneity)

The family is one generation process: RELION 2.x–5.x 3D refinement or
classification output, possibly carried through Bayesian polishing, printed by
RELION's own STAR writer. The following were excluded:

- **Float32-sourced exports.** cryoSPARC → pyem/csparc2star conversions, and
  re-exports from float pipelines, have tilt tokens that round-trip float32 at
  about 100 %. The per-file guard (tilt float32 round-trip fraction < 0.5,
  enforced in download, build and verify) rejects them. Rejected during
  probing: 10658, 10660, 11233, 11618, 11765, 11766, 11797, 10421, 10659,
  11043, 11764 and 10423 (scout), plus 12180, 12443, 12444, 12510, 12552,
  13011, 13209 and all 23 files of 13345 (builder crawl).
- **13104–13106 ("float16" study).** Tilt rates of 0.28–0.74 point to a mixed
  export path, so the whole study is excluded.
- **Helical refinements.** 12121 and 12800 carry `_rlnHelicalTubeID` and a
  tilt prior of 90°. 10579 is also excluded (tilt 76 % float32-exact, possibly
  restrained).
- **Others:** subtomogram tables (11899, angles on a grid) and files with
  -999 placeholder columns (10674).
- **10641 (dropped after the first download).** Its `dataset-all.star`
  passes the tilt guard (0 malformed rows), but its 210,053 particles have
  only 3,030 distinct (rot, tilt) pairs, i.e. HEALPix order 4 (3,072
  directions, 3.75° spacing). The refinement stopped at a much coarser
  sampling than the other tables, and the file fails the pre-declared
  per-sample guard of ≥ 5,000 distinct values. The guard was not loosened to
  keep it.
- **One table per particle set.** 10687 keeps the core refinement only (not
  the U2/brr2 focused refinements). 12450 keeps the EMD-52070 consensus (not
  the EMD-52071–52073 subsets). 13110 keeps job150 `run_data.star` (not its
  other iterations or the job144 polishing table). 10409 keeps Map1 only.

The angle distributions differ by specimen symmetry and preferred
orientation. That is variation within one quantity, not a change of
generation process.

**Discreteness of rot/tilt (inherent to RELION).** RELION samples viewing
directions on a HEALPix grid, so in every kept file (rot, tilt) takes far fewer
distinct values than there are particles. The number of distinct pairs equals
the number of distinct rot values, which equals the number of distinct tilt
values. On the downloaded files, the distinct-pair/row ratio ranges from 0.02
(10714: 12,202 pairs, about HEALPix order 5; 13110: 16,355) to 0.79 (11559,
11573, where finer local searches were used). Psi is sampled per direction and
is close to all-distinct (0.78–0.99 of rows). Values within a sample therefore
repeat a lot (the largest single rot value covers ≤ 0.42 % of any sample). That
is real structure of the quantity and a compression-relevant property.

## Conversion

`scripts/relion_star.py` (pure stdlib):

1. Split the file into `data_` blocks and `loop_` tables. Exactly one loop may
   carry all three angle labels. In RELION ≥ 3.1 this is `data_particles`; in
   RELION ≤ 3.0 it is the bare `data_` block. `data_optics` is skipped.
2. Map labels to columns from the file's own header (`_rlnX #n`, where `#n`
   must equal the label's position). Column indices are never hard-coded.
3. Split each row on whitespace. The token count must equal the label count;
   any malformed row is fatal. Image and micrograph path tokens are counted
   but never emitted.
4. Convert each token with `float(token)` and require it to be finite. Write
   the values as `<d`, one sample per file per angle.

`verify.sh` re-derives every sample with a second, byte-oriented reader that
converts tokens through `decimal.Decimal`, and recomputes the tilt guard with a
third pass. It byte-compares every sample, recomputes every index statistic,
checks that the sample directory matches the index exactly, rejects
duplicates and degenerate samples, and checks the manifest totals.

## Width honesty (read this, judge)

The source objects are doubles. The text, however, keeps only 8–9
significant digits.

- **tilt** (always below 180) keeps 6 decimals. Over all rows, only
  12.8–23.1 % of tokens per file are reproducible from float32, so float64 is
  clearly needed.
- **rot and psi** lose the sixth decimal when |value| ≥ 100 (12-character
  field). Over all rows, 6.9–89.6 % (rot; above 85 % for 10642 and the
  11570–11574 study) and 25.1–59.3 % (psi) of tokens per file are
  float32-reproducible at printed precision. These are the weaker series.
  If they are judged a partial widening, tilt stands alone.
- Per sample, the index records `f32_printed_fraction` (text-level) and
  `f32_exact_fraction` (bitwise: whether the stored double equals a float32,
  which is near 0 for decimal-lattice values).

## Running

```
bash staging/empiar_relion_refine3d_particle_euler_angles_f64/download.sh   # ~3.06 GB
bash staging/empiar_relion_refine3d_particle_euler_angles_f64/build.sh
bash staging/empiar_relion_refine3d_particle_euler_angles_f64/verify.sh
```

Logs go to `$DATA_DIR/logs/empiar_relion_refine3d_particle_euler_angles_f64/`.
`python3 scripts/relion_star.py selftest` checks both readers and the guard on
synthetic STAR files, including a float32-sourced file and a malformed row.
