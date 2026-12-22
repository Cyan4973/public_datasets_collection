# DSSP databank secondary-structure codes, large X-ray protein entries (uint8)

This recipe gives one uint8 sample per PDB entry. Each sample is the per-residue
DSSP 4.x secondary-structure state code of every modelled residue of every
protein chain in that entry. Each value is the ASCII byte from the STRUCTURE
column of the legacy DSSP file, unchanged:

| byte | code | meaning |
|---|---|---|
| 72 | `H` | alpha helix (4-turn) |
| 71 | `G` | 3-10 helix |
| 73 | `I` | pi helix |
| 80 | `P` | polyproline II helix (DSSP 4.x only) |
| 69 | `E` | extended strand in a beta ladder |
| 66 | `B` | isolated beta bridge |
| 84 | `T` | H-bonded turn |
| 83 | `S` | bend |
| 32 | ` ` | loop / no regular structure |

## Source and population

- Files: `https://pdb-redo.eu/dssp/db/pdb_0000<id>/legacy`, from the
  PDB-REDO/NKI DSSP databank (DSSP NKI 4.6.1, DATE=2026-04-21 on every probed
  file). The server answers 404 to HEAD, so `download.sh` checks liveness with
  a one-byte range GET.
- Population: an RCSB Search API v2 query (`rcsb_query.json`, run by
  `discover.sh` on 2026-12-21). The filters are X-RAY DIFFRACTION,
  `selected_polymer_entity_types = "Protein (only)"`, and
  `deposited_polymer_monomer_count >= 1000`. It returned 34,311 entries. The
  sorted, lower-case ID list is pinned in `population_ids.txt` (sha256
  `42119043ef767a3c96f35758c56c8fc87a6ef90f96c882f1f7cda1e1854eb5ad`). The
  recipe never re-queries, because the PDB grows weekly.
- Selection: `population[0::4]` (lines 1, 5, 9, ...), which gives 8,578
  entries. If the server throttles persistently, the documented fallback is
  `STRIDE=8 bash download.sh` (4,289 entries). `selection.tsv` records the
  stride, and the manifest must then be updated.
- The >=1000 deposited-residue filter keeps the median sample above the
  1,000-value floor without concatenating entries. Modelled residues can be
  fewer than deposited residues, so some samples hold fewer than 1,000 values.
  They are kept as they are, not padded. The size distribution is in
  `filtered/<id>/build_stats.json`.
- Restricting to X-ray, protein-only entries keeps the material to one
  generation process. NMR ensembles, cryo-EM models and nucleic-acid
  complexes are left out.

## Decode

1. Gunzip the file (it is stored as served with `Content-Encoding: gzip`).
2. Check that the first line contains
   `Secondary Structure Definition by the program DSSP, NKI version 4.` and
   that the `HEADER` line names `0000<id>`.
3. After the `  #  RESIDUE AA STRUCTURE` line, drop lines with `!` at byte 13.
   These are chain breaks, and `!*` marks a chain end.
4. Take byte 16 of every remaining line. It must be in `{H,G,I,P,E,B,T,S,' '}`,
   and the count must equal `TOTAL NUMBER OF RESIDUES` in the header.
   The total is read from the fixed columns 0-5 of that line (format
   `%5d%3d...`): when an entry has >= 10,000 residues and >= 100 chains the
   fields run together (e.g. `11935112` = 11,935 residues, 112 chains), so
   splitting on whitespace is wrong.
5. Write the bytes as-is to `samples/<id>/dssp_secondary_structure_code_u8/<pdb_id>.u8`.

Handling of the edge cases:

- A 404 on `/legacy` means the entry has no legacy-format file. It is logged
  as `skipped_404`, and the run fails if more than 10% of entries are skipped.
- Recently released entries (the new 10xx-14xx IDs) often have no file yet
  and show up as 404s.
- A well-formed DSSP file that declares and contains 0 residues (CA-only
  models such as 1c51, where DSSP assigns nothing) is kept, recorded as
  `empty` in `selection.tsv`, and excluded from the output. verify.sh checks
  that each such entry really has no residue lines.
- A payload that fails validation on 3 fresh fetches is recorded as `invalid`
  and skipped. The run fails if more than 1% of entries are invalid.
- The server returns intermittent HTTP 503s, which are retried.
- The mmCIF DSSP variant is never substituted, because it encodes loops as
  `.` instead of a blank and so uses a different alphabet.
- Streams with fewer than 2 distinct symbols (for example CA-only traces,
  which have no backbone H-bonds) are excluded as degenerate and listed in
  `build_stats.json`.
- Homo-oligomers repeat the same chain pattern inside one sample. This is a
  natural property of the record and is left in place.

`verify.sh` re-derives every sample with a separate code path: it finds the
STRUCTURE column from the table header and detects breaks from the `!` token
in the AA column. It compares bytes and sha256 against the build output, then
checks the alphabet, the floors (total >= 10,000 values, median >= 1,000), the
pooled top-symbol share (< 0.8), byte-identical samples (<= 5%), and the
manifest counts.

## Probe evidence (2026-12-21)

- 41 evenly spaced entries from the selection all returned 200, totalling
  3.03 MB gzip. All were DSSP 4.6.1, 2026-04-21.
- Residues per entry: median 1,362, min 913, max 6,344.
- Pooled codes: H 34%, E 21%, blank 17%, T 11%, S 9%, G 4%, P 1.8%,
  B 1.2%, I 0.6%.
- Extrapolated scope: about 8,500 samples, about 15M values (about 15 MB
  primary), about 630 MB of downloads.

## Realized build (2026-12-21)

- Selected 8,578 entries (stride 4). 8,277 samples were built.
- 295 entries returned 404 (3.4%, mostly recent IDs the databank does not
  have yet). 6 were CA-only with 0 residues (1c51, 1iyw, 1nt9, 1qo1, 3b5y,
  3p0a) and were excluded. 0 were invalid. 0 were degenerate.
- Every file was DSSP 4.6.1 (2026-04), so all files use one alphabet.
- 15,230,754 values (one byte each). Values per sample: median 1,412,
  p10 995, p90 3,137, min 165, max 30,498. 875 samples have fewer than 1,000
  values. They were not padded.
- 73,124 chain-break lines were dropped.
- Pooled codes: H 33.9%, E 20.7%, blank 18.0%, T 11.1%, S 8.8%, G 3.7%,
  P 1.8%, B 1.3%, I 0.7%.

## License and attribution

The DSSP databank usage policy (https://pdb-redo.eu/dssp/license) says: "Data
files contained in the DSSP databank ... are free of all copyright
restrictions and made fully and freely available for both non-commercial and
commercial use. Users of the data should attribute DSSP, the Protein Data Bank
and the original authors of that structural data." The parent PDB data are
CC0 1.0.

Please attribute:

- DSSP: M.L. Hekkelman et al., Protein Science 34(8) (2025) e70208, and
  W. Kabsch & C. Sander, Biopolymers 22 (1983) 2577-2637.
- The wwPDB / RCSB PDB.
- The original depositors of each entry (listed in the AUTHOR line of each
  DSSP file).

## Files

- `rcsb_query.json`, `discover.sh`, `population_ids.txt`: population
  definition and its pinned result
- `download.sh`: paced, resumable per-entry GETs with per-file semantic
  validation. Writes `downloads/<id>/selection.tsv` (status, bytes and sha256
  per entry).
- `build.sh` / `verify.sh` → `scripts/dssp_legacy.py build|verify`
