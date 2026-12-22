# DSSP databank secondary-structure codes uint8 development

## Outcome

Accepted `pdbredo_dssp_xray_large_protein_secondary_structure_codes_u8`. Each sample holds the per-residue secondary-structure state codes of one PDB entry. They come from the legacy-format files of the PDB-REDO/NKI DSSP databank (DSSP 4.6.1).

This is the corpus's first protein secondary-structure family at any width. The existing structural-biology families are all different quantities from different files:

- `wwpdb_mmcif_atom_coords_f32`: atom coordinates
- `wwpdb_structure_factors_f32`: structure factors
- `rcsb_volserver_xray_2fofc_density_u8`: electron density
- `alphafold_db_v6_long_protein_plddt_centi_u16`: AlphaFold pLDDT confidence

## Source and rights

- Files: `https://pdb-redo.eu/dssp/db/pdb_0000<id>/legacy`, one per entry, fetched gzip-encoded and paced at about 2 requests/s.
- Population: an RCSB Search API v2 query pinned in `rcsb_query.json`. The filters are X-RAY DIFFRACTION, `selected_polymer_entity_types = "Protein (only)"` and `deposited_polymer_monomer_count >= 1000`. The result, 34,311 sorted IDs, is committed as `population_ids.txt` (sha256 `42119043ef767a3c96f35758c56c8fc87a6ef90f96c882f1f7cda1e1854eb5ad`).
- Selection: `population[0::4]`, 8,578 entries.
- License: the DSSP databank usage policy says the data files "are free of all copyright restrictions and made fully and freely available for both non-commercial and commercial use". Original-form redistribution is unrestricted, and modified files must attribute the parent file. The parent PDB data are CC0 1.0. The manifest and README attribute DSSP (Hekkelman et al. 2025; Kabsch & Sander 1983), the wwPDB and the depositors.

## Shape and conversion

The natural record is one PDB entry's DSSP file. DSSP computes bridges and sheets across chains within the entry, and the databank serves one file per entry.

Conversion steps:
1. gzip-decompress the file.
2. Check the `DSSP, NKI version 4.` header and that the HEADER line names the requested entry.
3. After the `  #  RESIDUE AA STRUCTURE` header, drop chain-break lines (`!` at byte 13).
4. Take byte 16 of every remaining line and write it unchanged as raw uint8.

The alphabet is {H, G, I, P, E, B, T, S, blank}, and any other byte is fatal. The residue count must equal the header TOTAL NUMBER OF RESIDUES, read from fixed columns 0–5 because 5-digit residue counts and 3-digit chain counts run together. The mmCIF variant, which uses a different coil alphabet, is never substituted.

## Accepted output

- Selected entries: 8,578
  - 8,277 ok
  - 295 skipped on 404 (3.4%, almost all recent 9p–9z and extended-format IDs)
  - 6 CA-only entries with 0 residues, excluded (1c51, 1iyw, 1nt9, 1qo1, 3b5y, 3p0a)
  - 0 invalid
  - 0 degenerate
- DSSP version: 4.6.1, DATE=2026-04-21, on all 8,277 files
- Primary samples: 8,277
- Primary values and bytes: 15,230,754
- Values per sample:
  - minimum 165
  - p10 995
  - median 1,412
  - p90 3,137
  - maximum 30,498 (4v60)
- Samples below 1,000 values: 875, because modelled residues are fewer than deposited ones; kept unpadded
- Chain-break lines dropped: 73,124
- Pooled codes: H 33.9%, E 20.7%, blank 18.0%, T 11.1%, S 8.8%, G 3.7%, P 1.8%, B 1.3%, I 0.7%
- Byte-identical samples: 2 pairs
- Download: 632,875,996 bytes
- Strict v2: STRONG. Nearest family is `tr_train:fastq_phred_u8` (fdist 0.583, d_bf 5.9%). Transformer gap is −30.9%. No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py`: PASS with no warnings, run by me.
- `verify.sh`: run by me; 'verify ok'. It re-derives every sample on a second code path (column found from the header, breaks found from the AA `!` token) and compares bytes and sha256, alphabet, floors, top-symbol share (0.339) and duplicates (2 ≤ 5%).
- No network in build or verify: `build.sh` reads only local `.data/downloads` files and the pinned ID list.
- Third decoder: I wrote my own, and it matches the emitted bytes exactly on 4v60 (the `30498117` run-together total line), 6ql9, 6sz5, 10bm and 2fli. Raw file 10bm confirms that byte 16 is STRUCTURE and byte 13 is AA.
- Sample bytes: 8 random samples hold 7–9 distinct codes with mean run length 2.5–3.6, and helix and strand run lengths look physically plausible. Index min/max is (32,84). The version is uniform.
- Redundancy: about 8% of samples are ≥95% identical to another sample of the same length. This is ordinary PDB redundancy from re-deposited proteins, not a defect. Homo-oligomer chain repetition inside a sample is a natural property of the record (zlib-9 ratio median about 6, max 50).
- Skip pattern: the 404 skips are almost all recent releases, so there is no systematic size bias.
- License: I fetched https://pdb-redo.eu/dssp/license myself. It covers exactly the databank data files. No credentials anywhere, and depositor names are not emitted.
- Novelty:
  - `novelty.py` found no DSSP, secondary-structure or pdb-redo match locally, in the registry or downstream.
  - The type, instrument and archive queries each return 0.
  - The RCSB search URL is shared only for population discovery.
  - I labelled the family `new_quantity`, not `new_modality`, because categorical biological symbol streams exist (`pfam_seed_alignments_u8`, `encode3_wgbs_bismark_read_methylation_call_codes_u8`).
  - Tooling note: `novelty.py --url` crashes on an unrelated recipe URL ('Invalid IPv6 URL'), so I ran it through a scratch wrapper.
- Categorical codes: accepted as a documented symbol stream under the same precedent as the Bismark XM, 1000 Genomes StrictMask and Pfam alignment u8 families.
