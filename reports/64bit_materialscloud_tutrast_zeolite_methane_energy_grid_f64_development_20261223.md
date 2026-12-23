# TuTraSt methane-zeolite interaction energy grid float64 development

## Outcome

Accepted `materialscloud_tutrast_zeolite_methane_energy_grid_f64` from Materials Cloud Archive record bj9ac-bn156.

The family is the classical force-field interaction energy of one methane probe with a rigid all-silica zeolite framework, evaluated at every node of a regular 3-D grid over the unit cell. It is stored in kcal/mol, one zeolite framework per sample.

The local corpus has no force-field host-guest energy grid at any width. The closest volumetric computed-chemistry family is `electron_density_grid`, which exists only at 8 and 32 bits. Novelty is therefore labelled `new_quantity`.

Strict v2 measured the family as STRONG:
- The production Transformer compresses it 15.2% worse than the family's own best (`gap_pct` -15.19).
- The nearest neighbour is `local:sensorless_drive_diagnosis_uci:sdd_feat_041`, at fdist 0.166, d_bf 0.081 and c_top3 0.23, so it is not a clone.

## Source and rights

- Source: Materials Cloud Archive record bj9ac-bn156, doi:10.24435/materialscloud:2019.0011/v1. It is "TuTraST data for methane diffusion in IZA structures" by Mace, Barthel and Smit, published 2019-03-11, and is the data behind figure 7 of JCTC 2019 (doi:10.1021/acs.jctc.8b01255).
- Payload: `TuTraST_zeolite_methane.zip`, 301,767,510 bytes, MD5 `d63ad75faf11376781bcdc3468b924b9`, plus `README.txt` (1,793 bytes).
- License: CC BY 4.0. The record API gives `metadata.rights = [cc-by-4.0]`, which applies to the uploaded zip. `download.sh` re-checks the license on every run, together with the record id, DOI, title, published state and the pinned sizes and MD5s.

## Shape and conversion

Each natural record is one `TuTraST_zeolite_methane/<CODE>/<CODE>.cube` Gaussian-cube file. The README states: "{name}.cube contains the energetic grid data [kcal/mol]".

- **Parsing:** the header (2 comments, natoms and origin, 3 axis lines) and the atom lines are skipped. Then n_a·n_b·n_c Fortran `%12.6E` tokens are parsed with `float()` to the nearest binary64.
- **Storage:** values are written as little-endian IEEE float64 in the cube's stored outer-a / middle-b / inner-c order, with no rescaling, clipping, reordering or tiling.
- **Layout checks:** each (a, b) row must end on a line boundary, every token must match the E-format regex, and non-finite values or trailing data are fatal.
- **Exclusion:** `EWS.cube` is a 2,141-byte stub with 0 atoms and a constant 5×5×5 grid of -0.217382E-03. A content policy drops it (natoms == 0, fewer than 1,000 values or distinct values, or one value covering at least 80% of the grid), and the build fails unless the excluded set is exactly {EWS}.
- **Ignored files:** the cif, msd, out, png and `_TS.dat` files and the `__MACOSX/` entries.

Values run from -9.96 kcal/mol (adsorption wells) up to 2.4e30 (Lennard-Jones overlap inside framework atoms). The magnitude distribution is a smooth log-decay from about 1e1 to 1e20.

Per framework, 16–39% of values (median 32%) are exactly representable in binary32. That follows from 6-digit decimal text in the 1e3–1e8 range being integers. The source was not binary32 widened to float64.

## Accepted output

- Cube members validated: 115
- Excluded: 1 (EWS, `no_framework_atoms`)
- Primary samples: 114
- Primary values: 70,100,738
- Primary bytes: 560,805,904
- Minimum sample: 101,439 values (OSO, 51×51×39)
- Median sample: 409,779 values (gate) / 410,688 (`ingest_stats` upper median)
- Maximum sample: 11,239,424 values (MWF, 224³, 89,915,392 bytes)

Per-framework statistics:

| Statistic | Min | Median | Max |
|---|---|---|---|
| Negative fraction | 0.029 | 0.111 | 0.393 |
| Fraction above 1e3 | 0.355 | 0.670 | 0.824 |
| Distinct-value fraction | 0.068 | 0.575 | 0.983 |
| Top-value share | — | — | 0.000417 |

The local build and the independent byte-for-byte verification both completed successfully against the pinned archive.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** I ran `verify.sh` myself. Result: `verify_ok samples=114 bytes=560805904 values=70100738 excluded=['EWS']`. It uses an independent bulk tokenizer, byte-compares every sample, and recomputes every index field from the stored float64.
- **Bytes against source:** I decoded ATN, LTA, OSO and MFI with `struct` and matched them value for value against the first and last cube data lines. Example: `-0.837933E+01` is stored as -8.37933, hex `c020c2378ab0c88a`. Full binary64 mantissas confirm decimal-to-double parsing.
- **Distributions:** I histogrammed log10 magnitudes for ATN, FAU, MWF, VET, SOS and ITE. All show the same well-plus-LJ-wall profile. Per-framework minima stay in a narrow band (-10 to -5 kcal/mol), so the unit is consistent.
- **Duplicates and homogeneity:** no two frameworks share a grid shape. Grid spacing is uniform at 0.355–0.378 across all headers. No concatenation; one cube is one sample.
- **Exclusion:** I confirmed EWS is 0 atoms with a single constant value.
- **Rights:** I fetched the record API myself and confirmed `cc-by-4.0`, the DOI, the creators and the published state. No credentials in any script, and no personal data.
- **Novelty:**
  - `novelty.py --url` crashes inside the tool ("Invalid IPv6 URL" on an existing corpus URL), so I ran `--terms` and a manual grep of manifests, the registry and the ledger. Nothing matches bj9ac or 2019.0011.
  - `--type/--instrument/--archive` returned 0 matches for all three keys.
  - Term matches are unrelated: other Materials Cloud records (Wannier90, phase-field), zeolite powder XRD (f32), and the OpenMC cross-section "energy grid".
- **Strict v2:** the redundant, sibling-clone, fill and interleave lists were all empty.
