# PDB-REDO re-refined X-ray model per-atom B-factor uint16 development

## Outcome

Accepted `pdbredo_xray_final_model_atom_bfactor_centi_u16` after one repair cycle.

It is the first atomic-displacement-parameter family in the corpus. The existing protein-structure families hold other quantities:

- `wwpdb_mmcif_atom_coords_f32`: Cartesian coordinates from wwPDB files.
- `pdbredo_dssp_xray_large_protein_secondary_structure_codes_u8`: DSSP secondary-structure symbols, from a different PDB-REDO/NKI product.
- `alphafold_db_v6_long_protein_plddt_centi_u16`: predicted confidence, not refined displacement.

The first build mixed two quantities. In 430 older PDB-REDO cif files of TLS-refined entries, `B_iso_or_equiv` holds the residual B (with the TLS part subtracted) rather than the total B. The repair excludes those entries with a total-B rule, and `verify.sh` re-derives that rule independently.

## Source and rights

- Source: PDB-REDO databank (NKI; Joosten and Perrakis groups), `https://pdb-redo.eu/db/<id>/<id>_final.cif`. Each entry's `data.json` serves as a gate: BREFTYPE, DOTLS, VERSION.
- Population: RCSB Search API v2. The query selects X-ray diffraction, resolution_combined 1.8–2.8 Å and deposited_atom_count 3,000–60,000. It is pinned as `population_ids.txt`: 81,905 IDs, sha256 `e17739007e5351f8c443b6d87c0dba1771fcb77161d8b5a283a3aaf4471b20d3`.
- Download: 2026-12-22, stride 25, 3,277 entries selected. 2,900 ok, 133 not in PDB-REDO (404), 45 with a non-ISOT B model, 199 excluded by value policy, 0 invalid.
  - The uncompressed transfer for the ok cif files is 4,332,280,727 bytes; stored as gzip they take 1.53 GB.
  - PDB-REDO re-runs entries over time, so the per-file upstream sha256 is recorded in `selection.tsv` at download time.
- License: PDB-REDO Usage Policy (https://pdb-redo.eu/license, re-fetched by the judge). The databank files "are free of all copyright restrictions and made fully and freely available for both non-commercial and commercial use". Attribution to PDB-REDO and the original authors is requested, and modified redistribution must attribute the parent file. Parent wwPDB data are CC0 1.0. Every sample keeps its PDB ID.

## Shape and conversion

Each natural record is one PDB-REDO entry's final re-refined model. A sample holds the `_atom_site.B_iso_or_equiv` of every non-hydrogen atom_site row in file order: protein, nucleic acid, ligands, ions, waters, alternate conformers and zero-occupancy atoms. The source prints B with exactly two decimals, so the value is converted exactly by removing the decimal point. The result is integer centi-Å², stored as uint16 little-endian with no floating point.

Exclusions, all recorded:

- 198 cif files that print B with 3–4 decimals (PDB-REDO 8.15–8.21) are excluded rather than rounded, which keeps one tick lattice. This biases the set away from recent re-refinements. A 199th file holds a 999.00 value.
- 430 of 2,357 ok TLS entries fail the total-B rule (`tls_b_not_total`): 183 have no `_atom_site_anisotrop` loop and 247 have partial polymer coverage.
  - The rule requires (a) an anisotrop row for 100% of kept `group_PDB = ATOM` rows, and (b) |8π²/3·(U11+U22+U33) − B| ≤ 0.02 Å² for every matched atom.
  - No total B is reconstructed.
- Degeneracy rule (one value covers at least 50% of atoms): 5ech and 8sui.

## Accepted output

- Primary samples: 2,468 (541 non-TLS, 1,927 TLS with full anisotrop coverage)
- Primary values: 18,994,177
- Primary bytes: 37,988,354
- Sample size: minimum 2,911, median 5,834, maximum 56,883 values
- Value range: 200–64,364 (2.00–643.64 Å²); 24,516 distinct pooled codes; largest pooled single-value share 0.022%
- PDB-REDO versions: 7.29–8.22. Resolution 1.8–2.8 Å, median 2.2 Å.
- Aggregate SHA-256 of samples concatenated in index order: `c4303633adcb7f573084c2af35ef10742d9f129b4f185d40476dbaa55de94c3f`
- Strict v2: OK.
  - best_bf 1.393 (zl.delta_int); transformer gap −0.24%.
  - Nearest neighbour: local `itrdb_ring_width_um_u16` at fdist 0.229.
  - AlphaFold pLDDT sits at fdist 0.376 and is not a clone.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` passes with no warnings: 2,468 samples, median 5,833.0 (the mean of the two middle values).
- **verify.sh:** I ran it myself; exit 0 in 3m24s with identical counts and 0 byte-identical samples. build.sh and verify.sh make no network calls.
- **Bytes** (decoded with `struct` on a 10% stride of samples):
  - Last digits are uniform at 10.0% ± 0.04%, so the 0.01 Å² lattice is genuine.
  - The distribution is right-skewed, with 44% of values between 20 and 40 Å².
  - 0 hydrogen rows, 4.3% waters.
  - Only 2 samples have more than 1% of atoms at the 2.00 Å² floor (maximum 6.3%), against 20–31% pile-ups in the excluded residual-B files.
- **Total-B test, independent of the repaired rule:**
  - Method: from each file's own `_pdbx_refine_tls` T/L/S tensors and origin, with atoms assigned to groups by auth chain and residue range, I computed every polymer atom's TLS contribution B_TLS = 8π²/3·tr(T + A L Aᵀ + A S + Sᵀ Aᵀ), under both sign conventions for S.
  - Included TLS entries: in 39 of 39 testable random entries, 0.000 of atoms have B < B_TLS. B is the total B.
  - Partial-coverage exclusions: 12 sampled entries also show 0.000. The strict 100%-coverage rule is therefore conservative: it drops roughly 157–247 entries that are probably good, and it never admits residual-B entries. A possible later relaxation for atoms outside every TLS group was not required for acceptance.
  - No-loop exclusions: these files carry no TLS categories, so the test cannot be run on them; they stay excluded either way.
- **Non-TLS entries:** none has `_pdbx_refine_tls` records. Four (10le, 6nh5, 8q5v, 9u15) carry full anisotropic U tensors with B = Beq within 0.0055 Å², which is the same quantity.
- **Rights:** I re-fetched the license page; its quote covers the `/db` files.
- **Novelty:** breadth-key queries return 0. The term search finds only the u8 DSSP product from the same host, and nothing downstream. `novelty.py --url` crashes on a malformed URL in another recipe, so I confirmed by grepping the manifests by hand.
- **Volume:** 0.88% of the uncompressed transfer is kept. This is per-atom raw column material with no leaner source: `_final.pdb` holds residual B for TLS entries, and the server ignores Range and offers no compression. 38 MB of genuine per-atom signal makes that ratio tolerable.
