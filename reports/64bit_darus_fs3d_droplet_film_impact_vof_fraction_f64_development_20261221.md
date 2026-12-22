# FS3D droplet-film impact VoF liquid fraction float64 development

## Outcome

Accepted `darus_fs3d_droplet_film_impact_vof_fraction_f64`. It holds every published Volume-of-Fluid (VoF) liquid-fraction timestep of the FS3D direct numerical simulation of a hexadecane droplet hitting a thin hexadecane wall film (ITLR, University of Stuttgart).

This is the corpus's first sharp-interface phase-indicator field at any width. Each field is mostly exact 0.0 (air) and exact 1.0 (liquid). A one-to-few-cell PLIC interface band separates them, and its values are full-precision float64. Existing simulated-fluid families (`sim_fluid_field`: Hyburn pressure, PDEBench and The Well densities) are smooth dense fields. Strict v2 rates the family STRONG: the nearest family is `nd:elec_mt` at fdist 1.58, and the production Transformer is 26.73% worse than the OpenZL oracle (`best_bf` 507, top op `zl.tokenize_numeric_sorted`).

## Source and rights

- Source: DaRUS (University of Stuttgart Dataverse) doi:10.18419/DARUS-3102, version 1.0, released 2022-08-16, author Jonathan Stober (ITLR, GRK 2160 SP-C2). Dataverse dataset id 142365.
- Files used: `funs0000.hdf` … `funs0085.hdf`, 86 files of 8,390,656 bytes each. Their ids, sizes, Dataverse MD5s and XDMF times are pinned in `files.tsv`. `fs3d.xmf` (id 142464, 93,854 B, MD5 `0c81d9891ccd2becfddf7126de1b3b92`) is used to cross-check timestep order and times.
- Not fetched: the 86 `velvNNNN.hdf` velocity files and `netz_xyz.hdf`.
- License: dataset-level Dataverse `latestVersion.license` = CC BY 4.0 (`http://creativecommons.org/licenses/by/4.0`). It covers all 174 files. None are restricted or embargoed, there are no terms of access, and `fileAccessRequest` is false. Access is anonymous through `api/access/datafile/<id>`, which redirects (303) to pre-signed S3.

## Shape and conversion

- Natural record: one FS3D output timestep, i.e. one `funsNNNN.hdf` holding the single root dataset `/funs`.
  - Shape (1, 1024, 1024), IEEE binary64 little-endian, contiguous at file offset 2048.
  - Root attributes: `info='vof-function'`, `nr_cycle`, `t`, `gridsize=[1024,1024,1]`.
- One sample = one whole field, C order (z=1, y wall-normal, x from the symmetry axis), x fastest. There is no stride, tiling or trimming.
- Conversion: none. A fail-closed pure-stdlib HDF5 reader (`scripts/fs3d_h5.py`) finds `/funs` and copies the 8,388,608 payload bytes unchanged. It asserts:
  - superblock v0 and a single root link;
  - exact f64 LE datatype message, no filter pipeline;
  - contiguous layout at 2048 that ends the file;
  - root attribute `t` equal to the `fs3d.xmf` time.
- A synthetic self-test (valid files plus 11 mutations) runs before both build and verify.
- `verify.sh` uses its own separate walker. It byte-compares every sample with the source payload, recomputes the statistics, and rejects non-finite values, values outside [0,1], a missing phase, fewer than 100 fractional or 100 distinct values, and duplicates.

## Accepted output

- Primary samples: 86 (timesteps 0..85; t = 0, then 9.0009e-5 s to 5.100666e-4 s, Δt 4.82–5.17 µs; solver cycles 0..3709)
- Primary values: 90,177,536
- Primary bytes: 721,420,288
- Sample size: 1,048,576 values each (median 1,048,576)
- Exact 0.0: 60,008,315 (66.54%); per field 0.639–0.701
- Exact 1.0: 29,984,622 (33.25%); per field 0.297–0.358
- Fractional: 184,599 (0.205%); 2,021–2,413 per field. All distinct for t > 0; 1,367 distinct among 2,381 at t = 0 (geometric initial condition).
- -0.0, below 0, above 1, float32-exact fractional values: all 0
- Index min/max: 0.0 / 1.0 for every sample (from stored values)
- Aggregate SHA-256 of the 86 samples concatenated in timestep order: `943ed7e5949824c93daf49b66a557d2f2dff8f5f84a50bb0f0608e6bd958439d`

Caveats:
- All samples come from one simulation run and are temporally correlated. The precedent is `hyburn_argon_decompression_near_vent_pressure_f64`, one run with 180 snapshots.
- The material is extremely compressible (xz ≈ 440x per field). This is the defining property of the regime, not degeneracy: unlike the rejected `pdebench_sod6_shock_tube_f64`, every field carries 2,000+ unique full-precision interface values and the topology evolves.
- Minor wording: the manifest says the slice lies "on the x-minimum symmetry plane". Per the deposit, x-minimum is a symmetry boundary at column 0 (the droplet axis), and the published slice is a plane through it. The README's "column 0 on the symmetry plane" is the accurate reading.

## Judge checks

- `python3 tools/autocollect/gate.py staging/darus_fs3d_droplet_film_impact_vof_fraction_f64`: PASS, no warnings.
- `bash staging/.../verify.sh`: run myself, `verify ok` (86 byte-exact comparisons against the source payload; shares zero 0.66545, one 0.33251, fractional 0.00205).
- `build.sh`, `verify.sh` and `scripts/*.py` contain no network calls and read only `.data/downloads`. No credential patterns in any script.
- Rights: read `latestVersion.license`, `termsOfAccess`, `fileAccessRequest` and the per-file restricted/embargo flags in the API JSON fetched today.
- Bytes, inspected with stdlib `array`/`struct` scripts in `/tmp/autocollect/<id>/` on t = 0, 1, 2, 30, 60 and 85, plus all index rows:
  - Exponent and low-byte histograms of the fractional values are full-precision (all 256 low-byte values present); no value is float32-exact.
  - Geometry matches the EngMeta parameters: droplet column 683.7 cells ≈ D0 0.22 cm at dx ≈ 3.22 µm; film 188 full rows plus a partial row ≈ h0 0.061 cm; the 77-row droplet fall between t = 0 and 9e-5 s ≈ U0·t = 0.025 cm.
  - Liquid cell count falls about 960 per step, while the column-0 liquid falls 871 → 509 and the outer-column film stays at about 189. This fits a droplet merging and spreading radially in a slice of a 3D flow.
  - Consecutive steps differ in 0.45–0.51% of cells and share 0 fractional values. xz on three concatenated consecutive fields (57,284 B) equals the sum of the separate sizes (57,328 B), so they are not near-duplicates.
- Novelty: `novelty.py` crashes with `Invalid IPv6 URL` on an existing corpus URL (a tooling bug worth fixing separately), so I ran it through a `/tmp` wrapper that skips malformed corpus URLs.
  - URL matches are host-only, on other DaRUS DOIs.
  - The terms fs3d / vof / volume of fluid / droplet impact / wall film / hexadecane / volume fraction match only this candidate in the registry, downstream and downstream registry.
  - `--type` and `--instrument` return 0 matches; `--archive` returns only the unrelated pdebench (density f32) and ddacs (solid stress f64).
- Strict v2 (driver): STRONG; no redundant series, sibling clones, fill warnings or interleave warnings. The single series is one scalar component.
