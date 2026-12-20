# NAIF DSK type-2 Gaskell SPC ICQ small-body shape models: vertex X (km), float64

Native float64 body-fixed **X coordinates (km) of every vertex** of 6
independent global plate shape models of small bodies. NAIF built each one as
a SPICE DSK type-2 file with MKDSK from a stereophotoclinometry (SPC)
*implicitly connected quadrilateral* (ICQ) model:

| file | body / mission | Q | NV (= samples' values) | byte order |
|---|---|---|---|---|
| `dawn_ceres_grv_icq0256_v2.bds` | Ceres / Dawn (gravity team, R. S. Park) | 256 | 396,294 | LTL-IEEE |
| `dawn_vesta_grv_icq0512_v1.bds` | Vesta / Dawn | 512 | 1,579,014 | LTL-IEEE |
| `dawn_vesta_grv_icq1024_v1.bds` | Vesta / Dawn | 1024 | 6,303,750 | LTL-IEEE |
| `cas_enceladus_ssd_spc_1024icq_v1.bds` | Enceladus / Cassini (JPL SSD) | 1024 | 6,303,750 | BIG-IEEE |
| `near-a-msi-5-erosshape-v1_0_512q.bds` | Eros / NEAR (Gaskell) | 512 | 1,579,014 | LTL-IEEE |
| `phobos512.bds` | Phobos (Gaskell) | 512 | 1,579,014 | LTL-IEEE |

Realized scope: 6 samples, 17,740,836 float64 values, 141,926,688 bytes
(median 1,579,014 values). Download: 1,252,211,712 bytes (6 whole files,
sizes and SHA-256 pinned in `sources.tsv`).

## Material and homogeneity

- One generation process: Gaskell-style SPC global ICQ models converted by
  NAIF MKDSK (plate type 2) into DSK type 2. One quantity: the vertex X
  coordinate in km, in the body-fixed frame. One lattice: every value is
  within 2 ulp of a 5-decimal km value (1e-5 km = 1 cm). 93-99.9 % are exactly
  the nearest double; the rest are 1-ulp artefacts of MKDSK's text parser,
  kept as stored. One storage order: ICQ cube-face grid, 6 faces × (Q+1)².
- The 1e-5 km tick is the same for every file. Body size runs from Phobos and
  Eros (~13-17 km, 6-7 significant digits) to Vesta, Enceladus and Ceres
  (~250-490 km, 7-8 digits). Itokawa (0.3 km, 4-5 digits) is excluded for that
  reason.
- Only X is emitted (primary). Y and Z are sibling components of the same
  meshes and are left out, per the one-representative-per-sibling rule. They
  are still validated during the build.
- ICQ detail: NV = 6(Q+1)², not 6Q²+2. Each face stores its own (Q+1)² grid,
  so face-edge points appear twice (e.g. Enceladus Q128: 98,306 distinct of
  99,846). They are native vertices and are kept.

## What was excluded and why

- **Coarse tiers that are exact decimations.** NAIF publishes Q=128/256/512/
  1024 versions of some models. Range probes on 2026-12-20, confirmed on full
  arrays for Enceladus Q128 vs Q256 (25,542/25,542 grid points identical),
  show that Ceres v2 Q128 ⊂ Q256, Vesta Q128 ⊂ Q256 ⊂ Q512 and Enceladus Q128 ⊂
  Q256 ⊂ Q512 ⊂ Q1024. In each case the coarse grid is exactly every r-th point
  of the finer one, so keeping them would duplicate values.
- **Eros 64q** is not an exact decimation, but it is a near-duplicate of the
  kept Eros 512q. On the full arrays, 8,491 of 25,350 coarse grid points have
  a bit-identical X, 2,493 match in all of X, Y and Z, and 25,153 lie within
  1 m of the 512q point. It was dropped (25,350 values).
- **Kept tiers: Vesta Q512 and Q1024.** These are one published model per
  file and independent resamplings, not nested truncations. On the full
  arrays, 6,301 of 1,579,014 Q512 grid points (0.4 %) share an X with the
  corresponding Q1024 point, and 601 match in all three axes. `verify.sh`
  re-checks every same-body pair on X and fails if more than 5 % of the
  sampled coarse grid points match (observed 376/101,574).
- **Ceres v1 (all tiers) and Ceres v2 Q512/Q1024** store 10-decimal values
  (e.g. `-276.1295223566`), a 1e-10 km lattice and so a different regime.
  Ceres v2 Q256 is the 5-decimal rounding of that model.
- Bennu: OSIRIS-REx OLA lidar XYZ is already accepted
  (`orex_ola_l2_lidar_point_xyz_f64`). Didymos/Dimorphos: float32-widened
  vertices. `vesta_gaskell_256.bds`: a 2010 pre-Dawn model of unclear
  provenance. `phobos_2014_09_22`, `phobos_3_3`: not ICQ, 3-decimal.
  Ceres DLR/GRV regional tiles: different products (local tiles).
- PDS SBN Gaskell ICQ text models of further bodies (Saturnian satellites,
  Mathilde, Deimos) would fit, but `sbnarchive.psi.edu` answered scripted
  requests with a Cloudflare JavaScript challenge (2026-12-20).

## Decode

`scripts/das_dsk.py` is a pure-stdlib DAS/DLA/DSK reader:

- The file record gives IDWORD `DAS/DSK`, NRESVR and NCOMR, and the binary
  format `BIG-IEEE` / `LTL-IEEE`, which sets the byte order for the whole
  file.
- Directory records are walked from record 2+NRESVR+NCOMR. Run-length cluster
  descriptors (type code + count, then signed counts: positive means the next
  type in char→d.p.→int, negative the previous type) map each type's logical
  records to physical ones. The reader never assumes a segregated file.
- DLA: integer address 1 holds the format version (1000000), and 2/3 point to
  the descriptor list. Exactly one segment is required.
- DSK type 2: the integer component starts with NV, NP, …, then the plates.
  The d.p. component holds a 24-word DSK descriptor, 6 vertex bounds, the
  voxel origin (3), the voxel size (1), then 3·NV vertex doubles. X is every
  third double starting at d.p. address dbase+35.

`scripts/verify_dsk.py` is a separate implementation used only by
`verify.sh`. It maps each logical record to a physical record number
explicitly and unpacks X with struct. `scripts/selftest.py` builds synthetic
DSK type-2 files in both byte orders: non-segregated, two directories,
interleaved clusters with positive and negative counts, reserved and comment
records. It checks both readers bit-exactly and checks that wrong-Q,
out-of-range-plate and float32-widened files are rejected. The self-test runs
at the start of every build.

## Validation (build and verify)

Each file must have:

- the exact pinned size, and a SHA-256 equal to the `sources.tsv` pin and to
  download.sh's record;
- the pinned binary format, DLA version and one segment;
- DSK type 2 with the pinned center, surface, frame and data class;
- NV = 6(Q+1)², NP = 12Q², and every plate vertex id in 1..NV;
- per-axis vertex min/max exactly equal to the stored vertex bounds;
- on every axis, ≥ 99.99 % of values on the 1e-5 lattice within 2 ulp
  (observed 100 %), ≥ 90 % exact, and ≤ 1 % float32-exact (observed ~0.03 %).

`verify.sh` also re-derives every sample byte-for-byte, recomputes index
min/max from the stored doubles, rejects constant, degenerate or duplicate
samples, checks same-body tiers for decimation, and checks the floors and the
manifest counts.

## Scripts

- `download.sh`: curl `-fL -C -` with `--speed-limit 1024 --speed-time 120`
  into `.part` files, outer retry loop, no `--max-time`. Size, SHA-256 and DSK
  header checks run before a file is kept, and `checksums.sha256` is written.
- `build.sh`: self-test, then `scripts/build.py`. It writes
  `samples/<id>/dsk_spc_icq_vertex_x_km_f64/<file stem>.bin`,
  `index/<id>/samples.jsonl` and `filtered/<id>/file_stats.json`, which holds
  per-axis lattice statistics.
- `verify.sh`: independent re-derivation as above.

Logs: `${DATA_DIR:-.data}/logs/naif_dsk_spc_icq_small_body_shape_vertex_x_f64/`.

## License

NAIF rules (https://naif.jpl.nasa.gov/naif/rules.html): "SPICE kernels placed
on the NAIF server may be downloaded and used by anyone" and "Redistribution
of SPICE kernels distributed by NAIF is permitted as long as they have not
been modified". The rights basis is the same as for the accepted NAIF
SPK/CK recipes. The emitted arrays are extracts, not NAIF products.
