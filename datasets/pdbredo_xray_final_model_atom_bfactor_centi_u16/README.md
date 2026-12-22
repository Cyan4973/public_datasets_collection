# PDB-REDO re-refined X-ray models: per-atom B-factors (centi-A^2, uint16)

One primary series, `atom_b_iso_or_equiv_centi_u16`: for each selected PDB-REDO
entry, the `_atom_site.B_iso_or_equiv` value of every non-hydrogen atom of the
PDB-REDO final re-refined model, in file order, as exact integer centi-A^2
(B x 100) in little-endian uint16. One sample per entry.

## Source and rights

- PDB-REDO databank (NKI; Joosten and Perrakis groups): automated Refmac
  re-refinement of PDB X-ray entries. `https://pdb-redo.eu/db/<id>/<id>_final.cif`
  plus `https://pdb-redo.eu/db/<id>/data.json` (entry metadata).
- Usage policy (https://pdb-redo.eu/license, fetched 2026-12-22): the data files
  "are free of all copyright restrictions and made fully and freely available
  for both non-commercial and commercial use. Users of the data should
  attribute PDB-REDO and the original authors of that structural data."
  Modified redistribution requires attributing the parent file; parent PDB
  data are CC0 1.0. Every sample keeps its PDB ID.

## Selection

- `population_ids.txt` (pinned, sha256 `e1773900...20d3`, 81,905 IDs):
  RCSB Search API, `rcsb_query.json`: X-ray diffraction, resolution_combined
  1.8-2.8 A, deposited_atom_count 3,000-60,000. `discover.sh` documents
  the query; downloads never re-query.
- Every 25th ID (`population[0::25]`, 3,277 entries). This spreads the
  selection over deposition eras instead of taking the oldest IDs first.
- Gate per entry: PDB-REDO `data.json` `BREFTYPE` must be `ISOT` (individual
  isotropic B). Anisotropic and overall/grouped B models are skipped and
  recorded. In a 40-entry probe of this resolution window, all 40 were ISOT and
  1 entry was 404.

## Why mmCIF, not `_final.pdb`

The `.pdb` file is about 2.5x smaller, but for TLS-refined entries its B
column is the residual B only (`U VALUES : RESIDUAL ONLY`). For example,
atom 1 of 6lu7 reads 16.50 in the `.pdb` and 42.69 in the `.cif`. The mmCIF
`B_iso_or_equiv` is the full equivalent isotropic B, 8*pi^2*tr(U)/3, of the
TLS+residual tensor; it was checked against 6lu7's `_atom_site_anisotrop` row.
Non-TLS entries hold the plain isotropic B.

That is **not** true of every TLS entry. In 430 older PDB-REDO cif files of TLS
entries in this selection, `B_iso_or_equiv` is the residual B left after TLS
subtraction. Their data.json VERSION is mostly 7.29-8.13; 18 report 8.2-8.22.
These files have no `_atom_site_anisotrop` loop (183) or one that misses some
polymer atoms (247). Evidence from the acceptance judge: in 6h2n, B is below
the per-atom TLS contribution computed from the file's own T/L/S tensors for
about 94% of polymer atoms (0% in fully covered controls). The 2.00 A^2 floor
pile-ups also fall in this group (6h2n 30%, 8ryi 31%, 7th2 20%).

The build therefore keeps a TLS entry only if both of these hold:

- (a) every kept `group_PDB = ATOM` row has an anisotrop row with the same
  `id` (uncovered HETATM and water rows are allowed);
- (b) every matched kept atom satisfies
  `|8*pi^2/3*(U11+U22+U33) - B_iso_or_equiv| <= 0.02` A^2.

Entries that fail are excluded as `tls_b_not_total`. Total B is never
reconstructed from the TLS tensors. The `_refine.details` "U VALUES" text is
not used as the criterion, because "RESIDUAL ONLY" also appears in genuine
total-B files. With this rule the mmCIF keeps one quantity, total B in A^2,
across entries. TLS use is recorded per sample (`pdbredo_tls`), along with
`anisotrop_rows` and `polymer_atoms`.

## Atom policy

- model 1 only (any other model number excludes the entry);
- `type_symbol` H or D dropped (riding H copy the parent B; PDB-REDO final
  models normally contain none);
- everything else is kept in file order: protein, nucleic acid, ligands,
  ions, waters, all alternate-conformer rows, zero-occupancy atoms;
- B text must be `[0-9]{1,3}.[0-9]{2}` in (0, 655.35]. Otherwise the entry is
  `excluded_policy` (recorded, never clipped). The conversion is exact integer
  arithmetic.
- TLS entries must pass the total-B rule above (whole-entry exclusion).
- Degeneracy: an entry is dropped if its B is constant or a single value
  covers at least 50% of its atoms.

## Scripts

- `download.sh`: paced and resumable per entry. Fetches data.json (gate), then
  the full cif (the server ignores Range and serves no compressed variant).
  Validates both, records the upstream cif size/sha256 in
  `downloads/<id>/selection.tsv`, and stores the cif as `cif/<id>_final.cif.gz`.
  Statuses: ok, skipped_404, skipped_breftype, excluded_policy, invalid. It
  fails if 404 > 20% or invalid > 1%, and stops if the local footprint passes
  4.5 GB (`MAX_DISK_BYTES`). Fallback: `STRIDE=50`.
- `build.sh` -> `scripts/pdbredo_bfactor.py build`: re-checks sha256s, parses
  the `_atom_site` loop from its header (state-machine tokenizer), writes
  samples, `index/<id>/samples.jsonl` and `filtered/<id>/build_stats.json`.
- `verify.sh` -> `scripts/verify_bfactor.py`: an independent regex-tokenizer
  parser re-derives every sample and compares the bytes. It independently
  re-derives the TLS total-B rule from its own parse of the anisotrop loop:
  every indexed TLS entry must pass it, and every ok TLS entry missing from the
  index must fail it or be degenerate. It enforces two bounds:
  degenerate <= 1% of ok entries and `tls_b_not_total` <= 25% of ok TLS
  entries. It also runs a small synthetic TLS self-test and checks the
  index fields and min/max/sha256, the floors, the pooled top-value share
  (< 0.8), byte-identical samples, and that the manifest counts match.
- `scripts/pdbredo_bfactor.py selftest`: synthetic mmCIF self-test (quoted
  tokens, wrapped rows, ;-text fields containing fake loops, H/D dropping,
  policy violations, wrong entry name, HTML body). TLS cases: full coverage
  passes; a missing polymer anisotrop row, a Beq mismatch, or no anisotrop
  loop fails. `build.sh` runs it first.

## Realized scale (build 2026-12-22)

- Selection: 3,277 entries. 2,900 ok, 133 not in PDB-REDO (404), 45 non-ISOT
  B model, 199 excluded_policy, 0 invalid.
- 198 of the policy exclusions are cif files that print B with 3-4 decimals
  (PDB-REDO 8.15-8.21 runs). They are off the 2-decimal lattice, so they are
  excluded rather than rounded. This skews the set away from recent
  re-refinements (75 of them are 9xxx IDs). The remaining one has a 999.00
  value.
- TLS total-B rule: 430 of 2,357 ok TLS entries excluded (183 without an
  anisotrop loop, 247 with partial polymer coverage; no fully covered entry
  failed the Beq check). Conservative side: all 247 partial entries match
  Beq on their covered atoms. In 157 of them, every uncovered polymer atom has
  `pdbx_tls_group_id = ?`, i.e. it sits outside every TLS group, so its plain
  isotropic B is probably also total B. The other 90 files have no TLS group
  column, so the question cannot be settled for them. All 247 are excluded
  under the strict 100% coverage rule.
- Degeneracy rule: 5ech (constant 2.00) and 8sui (52% at one value). 4ye9 and
  3sju now fail the TLS rule first.
- Output: 2,468 samples (541 non-TLS, 1,927 TLS), 18,994,177 uint16 values,
  37,988,354 bytes. Median 5,834 atoms per sample, minimum 2,911.
  Pooled distinct codes: 24,516. Largest pooled single-value share: 0.022%.
- Local download footprint: 1.53 GB (gzip cif + data.json), fetched in 76 min.
