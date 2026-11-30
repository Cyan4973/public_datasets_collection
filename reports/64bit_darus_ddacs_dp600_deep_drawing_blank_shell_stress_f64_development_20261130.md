# DDACS DP600 deep-drawing blank shell-stress float64 development

## Outcome

Accepted `darus_ddacs_dp600_deep_drawing_blank_shell_stress_f64`. It holds Cauchy stress tensor histories of the DP600 sheet blank from 96 LS-DYNA explicit deep-drawing (OP10) simulations in the University of Stuttgart DDACS benchmark.

This is the corpus's first sheet-metal-forming FEM family. It is not a new modality: `zenodo_gia_stress_fields_f64` already holds simulated solid-mechanics stress tensors at 64-bit, from an ABAQUS glacial-isostatic viscoelastic Earth model. DDACS is a different source and physical regime: elasto-plastic dual-phase steel, shell elements, contact and friction with die, punch and binder, and springback. The measured breadth confirms the difference. zlsim gives OK, with the nearest family `sensorless_drive_diagnosis_uci:sdd_feat_005` at 0.0695 and GIA not the nearest. The novelty label is `new_content_same_modality`.

## Source and rights

- Source: DaRUS (Dataverse) doi:10.18419/DARUS-4801, *Deep Drawing and Cutting Simulations (DDACS) Dataset*, version 3.0 (released 2026-06-30), Baum & Heinzelmann.
- License: CC BY 4.0 at dataset level (`{name: 'CC BY 4.0', uri: http://creativecommons.org/licenses/by/4.0}`). All 23 files are unrestricted, there are no custom terms of use, and the Croissant `metadata.json` repeats CC BY 4.0. I re-checked this live on 2026-11-30, and `download.sh` re-checks the license on every run.
- Access: anonymous `api/access/datafile/<id>`, which redirects (303) to signed S3 URLs. HTTP range requests return 206.
- Pins:
  - `process_parameters` original CSV: sha256 `2cf53a03…bff0`, 2,154,304 bytes.
  - Croissant metadata: sha256 `94057820…648b`.
  - Each of the 18 corner zips: name, size and md5 checked against the Dataverse file list.
  - Each member: CRC32, size and local-header offset pinned in `selection.tsv` and re-checked against the live ZIP64 central directory.

## Shape and conversion

About 32,000 simulations are stored as `<index>.h5` STORED members of 18 ZIP64 corner packages of 18.6-44.3 GB each. `download.sh` reads each zip's 512 KiB tail (ZIP64 end-of-central-directory record plus central directory). It then range-fetches only the selected members, validates the local header, size and CRC32, and keeps the `.h5` files.

`build.sh` decodes `/OP10/blank/element_shell_stress` with a pure-stdlib HDF5 reader:
- superblock v0, symbol-table groups and v1 object headers;
- v1 chunk B-tree over chunks of (1, 1379, 1, 2), with a partial last element chunk because 11025 = 7×1379 + 1372;
- inflate, then unshuffle.

The build requires shape (4, 11025, 3, 6) and little-endian binary64, and requires the t=0 (undeformed) slab to be exactly zero before dropping it. It writes timesteps 1-3 (intermediate forming, end of stroke, after springback) bit for bit as one C-order sample per simulation: (3, 11025, 3, 6) = 595,350 values = 4,762,800 bytes.

Selection: drop the 396 rddac rows, group by the 6 geometry corners, sort by index, and take 16 per corner at positions floor((2k+1)n/32). This realizes:
- all 3 geometries, all 6 corners and all 18 corner zips;
- all 9 material-scaling, 6 thickness, 11 friction and 9 blank-holder-force levels;
- splits of 85 train, 5 val and 6 test.

Caveats, documented in the manifest:
- The springback state carries decimal-rounded values with about 5-6 significant digits (about 65% of values have 7 or fewer significant digits; 160,888-167,407 distinct per sample). The forming states use the full double mantissa. This is upstream content, sits at the same position in every record, and is kept whole.
- The Croissant metadata says 'Pa', but the magnitudes are MPa (mm-tonne-s units).

## Accepted output

- Primary samples: 96 (one simulation each)
- Values per sample: 595,350 (median 595,350)
- Primary values: 57,153,600
- Primary bytes: 457,228,800
- Downloaded member bytes: 1,913,026,591 (1,916,947,390 on disk including metadata)
- Value range: -824.6747 to +824.9531 MPa
- Maximum zero fraction: 8.4e-6
- Distinct values per sample: t1 = t2 = 198,450 of 198,450; t3 = 160,888-167,407
- Unique sample sha256: 96 of 96

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** my own run exited 0. The self-test passed, all 96 samples re-decoded byte-equal, and in all 96 the springback state equals `element_shell_stress_all_ipt` at points [3,0,6].
- **Local-only scripts:** build.sh and verify.sh read only local files. No credentials appear in any script.
- **Independent decode:** my own decoder shares only HDF5 path resolution with the recipe. It covers the object header, layout, chunk B-tree, inflate, unshuffle and per-cell placement. It reproduced samples 16206, 208327 and 400783 byte for byte, with 288 chunks and t0 all zero.
- **Physical consistency:** for plane-stress shells, det σ ≈ 0. The median |det|/|σ|³ was 2.4e-7 to 4e-4, against 1e-3 to 2.4e-2 for a control that takes components 2-3 from a random element. This shows the components of each element are assembled correctly across chunks.
- **Precision:** t1 and t2 are 0% float32-exact in the 6 samples inspected, so this is not a widened float32.
- **Near-duplicates:** adjacent same-corner picks share 0 bit-identical values in t1/t2, with relative L2 differences of 0.09-0.74.
- **Rights:** CC BY 4.0 and no restricted files, confirmed live from the Dataverse API.
- **Novelty:** `novelty.py` found no prior DDACS, deep-drawing or LS-DYNA material, locally or downstream. `--type sim_solid_field` shows GIA stress at f64, hence `new_content_same_modality`.
