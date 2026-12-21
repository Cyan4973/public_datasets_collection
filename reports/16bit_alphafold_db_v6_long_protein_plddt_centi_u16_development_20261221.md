# AlphaFold DB v6 long-protein pLDDT uint16 development

## Outcome

Accepted `alphafold_db_v6_long_protein_plddt_centi_u16`. Each sample is one protein's complete per-residue pLDDT profile from the AlphaFold Protein Structure Database v6. The population is reviewed UniProtKB/Swiss-Prot proteins of 1,000-2,700 residues.

This family is distinct from the accepted `alphafold_db_pae_matrices_f32`. That recipe keeps the residue-pair predicted aligned error matrices (Å, float32) from `predicted_aligned_error` documents. This recipe keeps the per-residue local-confidence score (pLDDT, 0-100) from the separate `confidence_v6.json` documents. No pLDDT family exists locally, in the registry, in the ledger or downstream.

## Source and rights

- Source: `https://alphafold.ebi.ac.uk/files/AF-<accession>-F1-confidence_v6.json`. AFDB v6 (release 2025-09-15, UniProt 2025_03), toolUsed "AlphaFold Monomer v2.0 pipeline", provider GDM.
- Population: `accessions.tsv` pins the UniProt 2026_04 REST stream `reviewed:true AND length:[1000 TO 2700]`. That is 18,250 rows; dropping fragments leaves 18,111.
- Documents present: 16,799 (328,931,833 bytes JSON). 1,312 accessions return HTTP 404 because AFDB has no model; most are viral proteins, which AFDB excludes.
- Pins: `pins.tsv` holds bytes, SHA-256 and residue count for each present document, plus the 404 set. Its sha256 is `17a909635720bf96da4e51a217ad761b41e9ad8cacbbe4b52210f862d3bf8827`, and finalize, build and verify all enforce it.
- License: CC BY 4.0. The live AFDB application bundle `main-4KOEGYQV.js` (458,555 bytes, sha256 `47af18f18e8546cb8ab5baf28934907daec1c3cf7cc5aeada6460336c184543e`) says: "AlphaFold data are available under the Creative Commons Attribution 4.0 International license (CC BY 4.0), except AlphaFold Kinome data ... CC BY-NC 4.0". The recipe uses no Kinome, AlphaMissense or AF3 material. `download.sh` re-resolves the bundle from the homepage and checks the phrases by content.

## Shape and conversion

Each natural record is one AFDB F1 confidence document, which holds the full per-residue pLDDT profile of one protein. The published `confidenceScore` values have exactly two decimals. Each is written as `k = round(score × 100)`, a uint16 little-endian integer in residue order, one file per protein. `residueNumber` and `confidenceCategory` are validated but not emitted. Validation covers:

- exact key set
- residueNumber == 1..L
- equal array lengths
- scores in 0..100 on the 0.01 lattice
- categories consistent with the D<50≤L<70≤M<90≤H bands

60 documents whose residue count differs from the pinned UniProt length are excluded and counted. These are models built on an older sequence version.

The published scores are IEEE binary16 values rounded to 0.01, and the recipe keeps the published decimal lattice as is.

The 1,000-residue lower bound excludes records below the median floor, as in the accepted Pfam profile precedent. The 2,700 upper bound is AFDB's single-model ceiling, so every record is one full-length model.

## Accepted output

- Accessions listed: 18,111
- HTTP 404 (no AFDB v6 model): 1,312
- Excluded for residue-count mismatch: 60
- Primary samples: 16,739, from 1,798 taxa (human 2,187, mouse 1,934, Arabidopsis 802, rat 653, fly 517, yeast 517, Dictyostelium 509, C. elegans 402, …)
- Primary values: 23,190,303
- Primary bytes: 46,380,606
- Sample size: minimum 1,000 values, median 1,271, maximum 2,699
- Value range: 187-9,900 centi-pLDDT; 2,810 distinct values; 93 distinct centi fractions; 0 fp16-inconsistent values
- Aggregate sample SHA-256: `9949ac73d63dc45613bfb1a2eccbd4b9a3488254a7c0aaee67434a2bc739aba9`
- Strict v2: OK. best_bf 1.40, top op `zl.delta_int`, gap_pct 0.95, nearest fdist 0.358 (`ncei_itrdb_tree_ring_width_um_u16`). No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate and verify.** `gate.py` passed with no warnings. I ran `verify.sh` myself: in 21 s it re-derived all 16,739 samples from the pinned JSON with exact Decimal arithmetic and byte-compared them.
- **Local-only build.** `build.sh` invokes only `scripts/plddt.py build` on local files, and plddt.py has no network imports.
- **The download that ran is the current one.** `download.sh` and `plddt.py` predate the logged download (2026-12-21 00:06-03:42), which completed 4 retry passes with 0 pending. The committed `pins.tsv` is byte-identical to `realized_pins.tsv`.
- **Bytes match the source.** I decoded 11 samples with `struct` (random organisms plus BRCA1, mTOR and Q09472); every one equals its JSON `confidenceScore × 100`.
- **Values match AFDB.** The BRCA1 sample mean, 41.5946, matches the AFDB API `globalMetricValue` of 41.59. The profiles make biological sense: BRCA1 is mostly disordered (median 31.2) and mTOR mostly ordered (median 84.3).
- **Global distribution.** Bands are D<50 24.9%, L 8.2%, M 33.7%, H 33.1%. The most common value holds only 0.28%. Per-sample medians range from 23.7 to 98.8.
- **fp16 provenance.** Only 561 distinct values fall in [64,100], against the 576 that fp16's 1/16 spacing allows. The uint16 width is honest: the range needs 14 bits.
- **Near-duplicates.** Same-length profiles within 0.5 pLDDT mean difference form 309 clusters, mostly orthologs from bacterial strains. They add 930 redundant samples (5.6%). Within those pairs only a median 9% of values are identical, and no pair is within 0.05. I treat this as acceptable natural Swiss-Prot redundancy.
- **404s are real.** They cluster on viral taxa with old sequence dates. I HEAD-probed 4 absent accessions (all 404; P17595 is Barley stripe mosaic virus, and its API record is empty) and one present accession (200).
- **Novelty.** `novelty.py` with the host and pLDDT terms finds only the PAE recipes (32-bit, a different quantity). There are 0 members for this type, instrument and archive. I checked the PAE recipe's scripts: it does not fetch confidence JSON.
- **Licence.** I read the licence passage in the downloaded bundle myself.
- **Minor documentation nit, not blocking.** The README attributes 404s to UniProt moving on after 2025_03. In fact most 404s are viral or otherwise AFDB-excluded entries, many with sequences dated before 2010.
