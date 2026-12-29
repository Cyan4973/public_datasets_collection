# FS3D FC-72 heated-CaF2 droplet pressure float64 development

## Outcome

Accepted `darus_fs3d_fc72_heated_caf2_droplet_pressure_f64`. It has one primary series, `fs3d_fc72_caf2_fluid_pressure_f64`: the cell-centred pressure field from the FS3D VOF/PLIC conjugate-heat-transfer DNS (ITLR, University of Stuttgart) of a 1.02 mm FC-72 (perfluorohexane) droplet. The droplet impacts at 0.26 m/s (We = 14, Re = 955) on a super-hydrophobic (contact angle 180°) CaF2 substrate held at 342 K.

This is the third local FS3D family, after `darus_fs3d_droplet_film_impact_vof_fraction_f64` (DARUS-3102, VOF fraction) and `darus_fs3d_hot_substrate_droplet_temperature_f64` (DARUS-6475, water on Si, temperature). It is the first FS3D pressure field and the first use of the DARUS-5363 deposit. After Hyburn argon decompression, it is the second simulated float64 pressure field in the corpus. Novelty kind: new content in a known modality.

## Source and rights

- Source: DaRUS (University of Stuttgart Dataverse) doi:10.18419/DARUS-5363, version 1.0, released 2025-12-01T08:48:25Z. 265 files, none restricted.
- Files used: `pres0002.hdf`, `pres0004.hdf`, …, `pres0050.hdf` (25 × 33,559,536 B), plus `fs3d.xmf` (151,267 B, MD5 `dc521755b77401bc38d4ccb42ec90a58`). The ids, sizes, Dataverse MD5s and XDMF times are pinned in `files.tsv`.
- License: CC BY 4.0, the dataset-level Dataverse license (`latestVersion.license = {name: 'CC BY 4.0', uri: http://creativecommons.org/licenses/by/4.0}`). It covers every deposited file. No termsOfUse or termsOfAccess, and access is anonymous.
- download.sh re-validates on every run: license, version 1.0, title, persistent URL, the full pres0000..pres0050 list, and every pinned id, name, size and MD5. It fetches whole files with resumable, stall-bounded curl and MD5-checks each one.

## Shape and conversion

Each `presNNNN.hdf` has:
- an HDF5 superblock v0;
- one root dataset `/funs` of shape (256,128,128) = (z wall-normal, y, x), IEEE binary64 LE;
- chunked storage (64,64,128): 8 unfiltered full-size chunks from offset 4776, indexed by a single-leaf v1 chunk B-tree;
- root attributes `info = 'pressure [g/cm s^2] parallel'`, `t`, `nr_cycle`, and `gridsize = [128,128,256]`.

The pure-stdlib walker fails closed on any other structure. It reassembles the 128-value x-runs into C order without touching the bits.

Layers z = 0..79 are the CaF2 solid, where the solver stores bitwise +0.0. Build and verify assert this for every file and drop the block at the solid/fluid boundary. Each sample is the whole fluid block z = 80..255: a C-order (176,128,128) little-endian float64 array.

Selection is every second post-initial snapshot. All 50 would be 1.15 GB, above the 1 GB cap.

## Accepted output

- Primary samples: 25 (one per snapshot, t = 0.8 … 20.0 ms in 0.8 ms steps)
- Values per sample: 2,883,584 (median 2,883,584)
- Primary values: 72,089,600
- Primary bytes: 576,716,800
- Value range: −448.657 to 2,895.682 g/(cm s²). Negative share per sample 4.7–21.0%.
- Distinct values: 2,883,584 in every sample (top value count 1). float32-exact share 0.0.
- Aggregate SHA-256 of the samples concatenated in snapshot order: `1b352c1be756fabfb504c2db6ecc31c280d6fc43afd4394df07e1b7e70069c9a`
- Strict v2 (driver): verdict OK.
  - Own held-out ratio 1.646 (top op `zl.delta_int`), gap_pct −3.49.
  - Nearest family `dandi_001851_fly_freeflight_wing_body_kinematics_f64:body_orientation_deg_f64`: fdist 0.131, d_bf 3.2%, c_top3 5.9%, neighbour gap −16.71%.
  - Not a clone, because gap compatibility fails (13.2 pp apart).
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh` re-run by the judge: PASS. The self-test passed, then all 25 samples were byte-identical to blocks re-derived independently from the MD5-checked source files. Solid blocks are all zero, and manifest counts and sizes match.
- Independent byte checks (stdlib, /tmp):
  - 2,000 random cells per snapshot for 0002, 0026 and 0050, read from raw chunk addresses, match the samples. Solid rows z<80 are all-zero bytes.
  - Distributions: about 93% gas (|p|<1) and about 5.7% droplet interior (p>100).
  - Physics: the late-time gas hydrostatic head of 0.19 at z=80 matches ρ_air·g·0.165 cm, the droplet plateau of about 380 matches 2σ/R for FC-72, the top plane is about 0, and the droplet lifts off the wall after about 12.8 ms.
  - Encoding: mean trailing zero bits 1.00 (full mantissa); exponents and ranges are consistent with IEEE754 float64.
  - Duplicates: consecutive snapshots share no identical values at the same position. The x/y transpose is near-symmetric (axisymmetric impact) but 0% bit-identical.
- Rights: confirmed CC BY 4.0 in the downloaded dataset.json and with a live API call. No restricted files and no credentials in any script.
- Novelty:
  - DARUS-5363 appears in no datasets/ manifest, registry row or other staging recipe.
  - `novelty.py --type sim_multiphase_pressure_field`: 0 families. The same-instrument and same-archive families are other quantities or deposits.
  - `novelty.py --url` crashes on every real URL (it raises 'Invalid IPv6 URL' while normalizing an existing recipe's URL). This is a tooling bug for the driver to fix; the URL/DOI check was done by grep.
- Minor documentation imprecisions, not worth a repair:
  - The manifest says negative excursions reach "about −300"; the actual minimum is −449.
  - The citation says "et al."; Dataverse lists two authors.
  - The builder's summary reads the nearest family's own gap (−16.7%) as a gap measured on these bytes.
