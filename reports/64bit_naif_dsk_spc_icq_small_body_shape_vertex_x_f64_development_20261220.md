# NAIF DSK Gaskell SPC ICQ small-body shape-model vertex X float64 development

## Outcome

Accepted `naif_dsk_spc_icq_small_body_shape_vertex_x_f64`. It is the first shape-model and mesh-vertex family at 64 bits in the local corpus. The 6 primary samples cover 5 small bodies. Each sample is the complete vertex X array of one published NAIF SPICE DSK type-2 plate model, built by NAIF MKDSK from a stereophotoclinometry (SPC) implicitly-connected-quadrilateral (ICQ) global shape model.

This family is distinct from the accepted `orex_ola_l2_lidar_point_xyz_f64`, which holds interleaved Bennu x,y,z lidar returns in metres, in scan order. Here the material is one de-interleaved X component, in km, on a regular cube-face ICQ grid, from photoclinometric shape solutions. It is also distinct from the accepted NAIF SPK/CK recipes, which are other kernel types (ephemeris and attitude). Strict v2 verdict is OK: nearest family `local:sensorless_drive_diagnosis_uci:sdd_feat_012`, fdist 0.1305, d_bf 0.31, c_top3 0.99, gap_pct -3.77.

## Source and rights

- Source: NASA/JPL NAIF kernel server, at `pub/naif/DAWN/kernels/dsk`, `pub/naif/CASSINI/kernels/dsk`, `pub/naif/generic_kernels/dsk/asteroids/eros` and `pub/naif/generic_kernels/dsk/satellites`.
- Files, each pinned by exact size and SHA-256 in `sources.tsv`:

| file | body / mission | Q | bytes | format |
|---|---|---|---|---|
| `dawn_ceres_grv_icq0256_v2.bds` | Ceres / Dawn Gravity Team (SPC171219S) | 256 | 30,365,696 | LTL-IEEE |
| `dawn_vesta_grv_icq0512_v1.bds` | Vesta / Dawn Gravity Team (SPC221108S) | 512 | 112,483,328 | LTL-IEEE |
| `dawn_vesta_grv_icq1024_v1.bds` | Vesta / Dawn Gravity Team (SPC221108S) | 1024 | 420,804,608 | LTL-IEEE |
| `cas_enceladus_ssd_spc_1024icq_v1.bds` | Enceladus / Cassini (JPL SSD SPC) | 1024 | 420,443,136 | BIG-IEEE |
| `near-a-msi-5-erosshape-v1_0_512q.bds` | Eros / NEAR (Gaskell) | 512 | 111,434,752 | LTL-IEEE |
| `phobos512.bds` | Phobos (Gaskell Phobos Shape Model V1.0) | 512 | 156,680,192 | LTL-IEEE |

- Download total: 1,252,211,712 bytes.
- Rights: the NAIF kernel rules (https://naif.jpl.nasa.gov/naif/rules.html) say "SPICE kernels placed on the NAIF server may be downloaded and used by anyone", "Redistribution of SPICE kernels distributed by NAIF is permitted as long as they have not been modified", and "No fees or licensing are required". The accepted NAIF SPK/CK recipes rest on the same basis.

## Shape and conversion

- Natural record: one DSK file, which holds one published global plate model of one body at one ICQ resolution. One sample per file.
- Decode: `scripts/das_dsk.py`, a pure-stdlib DAS reader.
  - The file record gives IDWORD `DAS/DSK` and the FORMAT field, which sets the byte order for the whole file.
  - It walks the directory chain using the run-length cluster descriptors, so it handles non-segregated layouts.
  - It then reads the DLA descriptor (format version 1,000,000, exactly one segment) and the DSK type-2 header: integer NV/NP, then the d.p. descriptor, bounds, voxel origin and voxel size, then 3·NV vertex doubles.
  - X is every third double from d.p. address dbase+35. It is written as little-endian float64 in native vertex order, byte-swapped for the BIG-IEEE Enceladus file.
- Validation in the build:
  - NV = 6(Q+1)² (ICQ face-edge points are stored twice and are kept) and NP = 12Q²;
  - every plate vertex id is in 1..NV;
  - per-axis min/max exactly equal the stored vertex bounds;
  - on every axis, at least 99.99% of values are within 2 ulp of the 5-decimal lattice, at least 90% are exact, and at most 1% are float32-exact.
- Exclusions:
  - coarse ICQ tiers that are exact grid decimations of a kept finer tier (Ceres v2 Q128; Vesta Q128 and Q256; Enceladus Q128, Q256 and Q512);
  - Eros 64q, a near-duplicate of 512q;
  - Ceres v1, and Ceres v2 Q512/Q1024, which store 10 decimals (a different lattice);
  - Itokawa, a 0.3 km body with only 4–5 significant digits;
  - Didymos and Dimorphos (float32-widened) and Bennu (covered by OLA);
  - the pre-Dawn `vesta_gaskell_256` and the non-ICQ 3-decimal Phobos models;
  - the regional tiles.
- Y and Z are not emitted, as siblings of X.

## Accepted output

- Primary samples: 6
- Primary values: 17,740,836
- Primary bytes: 141,926,688
- Median sample: 1,579,014 values. Minimum 396,294 (Ceres Q256); maximum 6,303,750 (Vesta Q1024, Enceladus Q1024).

| sample | values | min (km) | max (km) | exact 5-decimal | float32-exact | sha256 prefix |
|---|---|---|---|---|---|---|
| dawn_ceres_grv_icq0256_v2 | 396,294 | -486.35972 | 483.55794 | 0.99767 | 0.00034 | b639e37820c86a17 |
| dawn_vesta_grv_icq0512_v1 | 1,579,014 | -283.75601 | 291.65403 | 0.99523 | 0.00032 | a62cc9efc190c659 |
| dawn_vesta_grv_icq1024_v1 | 6,303,750 | -283.88831 | 291.66542 | 0.99527 | 0.00033 | 9adf2e5ebc5f9eba |
| cas_enceladus_ssd_spc_1024icq_v1 | 6,303,750 | -256.1983 | 257.29038 | 0.99500 | 0.00032 | 37b85f1fb1ec3c27 |
| near-a-msi-5-erosshape-v1_0_512q | 1,579,014 | -17.57339 | 15.09811 | 0.95707 | 0.00032 | 5f1dd6d22f020986 |
| phobos512 | 1,579,014 | -13.44003 | 12.7628 | 0.95329 | 0.00031 | 4915d995c35474fe |

In every file, 100% of values are within 2 ulp of the 1e-5 km lattice. The non-exact remainder are 1-ulp artefacts of MKDSK's text parser, kept as stored.

## Caveats

- **Vesta keeps two tiers of one SPC solution.** Q512 and Q1024 are both the Dawn Gravity Team model SPC221108S, rendered on two ICQ grids. NAIF gives them separate surface IDs (20103 and 20104). The judge measured the matching grid points:
  - 6,301 of 1,579,014 (0.4%) X values are bit-identical;
  - |dX| has median 3.2 m, p90 15.8 m and maximum 201 m, against 630 m along-row spacing.

  Q512 is a resampling, not a decimation, and its low-order digits differ. It still shows the same surface at half resolution, about 9% of the primary bytes. The manifest description's "6 independent published ... plate models" should be read in that light.
- **Phobos512 is labelled a demonstration file.** NAIF's `phobos512.cmt` says "This file is for demonstration purposes only." Its vertex X sequence is bit-identical, including the 1-ulp artefacts, to ESA's `ROSETTA/kernels/dsk/PHOBOS_M003_GAS_V01.BDS`. That file documents its source as Gaskell Phobos Shape Model V1.0 (PDS VO1-SA-VISA/VISB-5-PHOBOSSHAPE-V1.0, ICQ Q=512). The material is the genuine Gaskell model, and only one copy is kept.
- **Sample count is limited by the source.** The NAIF tree was enumerated, and the PDS SBN Gaskell ICQ text archive (`sbnarchive.psi.edu`) returns a Cloudflare 403 challenge. Those text models would in any case lack MKDSK's 1-ulp artefacts, which is a slightly different low-bit regime.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` passed with no warnings.
- **Verify:** `bash staging/<id>/verify.sh` passed in 20.6 s. It rebuilds all 6 samples byte-for-byte with the independent `verify_dsk.py`, re-checks the pins, structure, bounds, lattice and float32 rates, index min/max, duplicates, floors and manifest counts, and finds 376/101,574 matching Vesta grid points against the 5% limit. build.sh runs the synthetic self-test, then builds from `.data/downloads` only; it makes no network calls and contains no credentials.
- **Bytes:** inspected with stdlib `array` and `struct` from `/tmp/autocollect/<id>/`:
  - ranges match body radii;
  - quantiles are roughly symmetric about 0;
  - smooth row-major grid runs, with no zero diffs and a distinct ratio of 0.73–0.99;
  - exponent patterns are consistent with IEEE754 doubles, and the float32-exact rate of about 0.03% rules out widening;
  - X only, de-interleaved.
- **Vesta near-duplicate check:** the full-grid |dX| distribution above.
- **Provenance:** read from the in-file DAS comment areas (Dawn Gravity Team SPC README IDs, MKDSK setup). Phobos was cross-checked with a 3 MB range GET of ESA's Gaskell Phobos DSK, which matches bit for bit.
- **Rights:** I opened the NAIF rules page myself; the quotes above are verbatim.
- **Novelty:**
  - `novelty.py --url` crashes on a bracketed URL in some existing recipe (`ValueError: Invalid IPv6 URL` from `urlparse`). I ran it through a /tmp wrapper that catches the error; this is a tool bug for the maintainers.
  - URL matches are only the NAIF SPK/CK recipes.
  - Term search found no DSK or shape-model family locally, in the registry, the ledger or downstream.
  - mesh_geometry members exist only at 8, 16 and 32 bits.
  - Strict v2 reports OK, with no redundant series, sibling clones, fill warnings or interleave warnings.
- **Population:** I probed the NAIF DSK directory listings (generic, DAWN, CASSINI, ORX, ROSETTA, pds4) to confirm the scope is source-limited.
