# Foldseek AFDB Swiss-Prot 3Di structural-alphabet uint8 development

## Outcome

Accepted `foldseek_afdb_swissprot_3di_structural_alphabet_u8` after one repair cycle.

The recipe emits Foldseek **3Di** strings. 3Di is a learned 20-state alphabet: a VQ-VAE assigns each residue a state from the backbone geometry of residue *i* together with that of its spatially nearest residue *j*. One sample is the 3Di string of one canonical AlphaFold DB v6 Swiss-Prot predicted structure with at least 1,000 residues.

It sits next to three accepted families but is distinct from each:
- the DSSP secondary-structure families (`pdbredo_dssp_xray_large_protein_secondary_structure_codes_u8`, `hf_mdcath_md_trajectory_dssp_secondary_structure_codes_u8`), which use a different alphabet and a different quantity;
- the amino-acid symbol families (`pfam_seed_alignments_u8`, `ncbi_refseq_viral_genomes_u8`);
- `alphafold_db_v6_long_protein_plddt_centi_u16`, which covers a similar protein population but comes from different files and measures a different quantity.

The first judge pass asked for a repair. 5,122 of the original 21,943 samples were UniProt isoform models (`AF-<acc>-<n>-F1-model_v6`), so one gene could appear as up to 37 near-copies. The repaired recipe keeps canonical entries only.

## Source and rights

- Source: `https://foldseek.steineggerlab.workers.dev/afdb_swissprot.tar.gz`, the database that `foldseek databases Alphafold/Swiss-Prot` downloads.
  - 1,557,648,318 bytes; etag `"8df3daa78179a1e5911701eb2b97e7d3-186"`.
  - Uploaded Tue, 07 Oct 2025 11:39:42 GMT.
  - SHA-256 `2ae623b90e74ab8a42b6840f61f2ed3edfa2d4e006e04d6afa0eec5284c73d35`.
- Snapshot: `afdb_swissprot.version` reads `v6<TAB>2025_03`.
- Kept members, each pinned by size and sha256:
  - `afdb_swissprot_ss` (218,602,219 B)
  - `afdb_swissprot_ss.index` and `afdb_swissprot.index` (identical)
  - both `.dbtype` files (`00000000`)
  - `afdb_swissprot.lookup`
- License: CC BY 4.0. The listing page that hosts the file states "All files are available under a Creative Commons Attribution 4.0 International License". AlphaFold DB is itself CC BY 4.0.

## Shape and conversion

- **Natural record:** one MMseqs entry, i.e. one AFDB predicted protein. The 3Di string sits at `(offset, length)` in the `_ss` index and ends with `\n\0`, which is stripped.
- **Representation:** the bytes are written unchanged as uint8 ASCII letters `ACDEFGHIKLMNPQRSTVWY` (65..89). There is no remap, the same treatment as the accepted DSSP code families.
- **Structural checks (all fatal):**
  - dbtype must be 0: uncompressed, no extended flags.
  - The `_ss` index must be byte-identical to the amino-acid index, so each 3Di length equals the residue count.
  - Entries must be contiguous and cover the whole data file.
  - Every byte must be in the alphabet.
- **Selection:**
  - The lookup name must be canonical: `^AF-([A-Z0-9]+)-F1-model_v6$`.
  - The entry must have at least 1,000 residues. This is the same length rule as the PDB-REDO DSSP recipe.
  - Isoform models are excluded because they are near-duplicate 3Di strings of their canonical entry. For example, P05661's 25 isoform models are 91-95% position-identical to its canonical string.

## Accepted output

| quantity | value |
|---|---|
| Source entries | 590,183 (550,129 canonical, 40,054 isoform models) |
| Canonical entries with ≥ 1,000 residues | 16,821 |
| Isoforms with ≥ 1,000 residues (skipped) | 5,122, of which 4,860 have their canonical entry kept |
| Primary samples | 16,821 |
| Primary values / bytes | 23,308,403 |
| Sample length | min 1,000, median 1,272, max 2,699 |
| Distinct states | 20 |
| Pooled shares | D 28.4%, V 18.0%, P 8.1%, L 7.4%, S 7.2%, … M 0.6% |
| Order-0 entropy | 3.50 bits |
| Symbols repeating the previous one | 38.8% |
| Samples > 80% one state | 296 (low-confidence disordered proteins) |
| Byte-identical duplicates | 0 |
| Aggregate decoded SHA-256 (index order) | `e0405b152db56ddc6c1c9dd62af8e7a0aaeb299105da4b903f4513894e7d6dc1` |

**Strict v2 (driver):** OK.
- Nearest family: `tr_ood:pfam_seed_alignments_u8` at fdist 0.3755 (d_bf 0.34, c_top3 0.35).
- best_bf 1.97 (top op `zl.range_pack`), transformer gap -1.96%.
- No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **Verify:** my own `verify.sh` run printed `verify OK` with the figures above.
- **Selftest:** run under `/tmp/autocollect/`. It passes, including the isoform-skip assertion and both negative tests (non-alphabet byte, compressed dbtype). `verify-members` confirms all 6 pinned sha256 values.
- **Counts from source:** I parsed the raw lookup and `_ss` index myself and reproduced every count in the table above.
- **Samples against source:**
  - 9 samples (7 random, plus the first and last) are byte-equal to the source slices.
  - All 16,821 index rows match their files on size, sha256 and min/max.
  - No accession contains `-`, and no base accession appears twice.
- **Byte statistics:** I computed the distribution, entropy, run and per-sample top-share figures with stdlib Python. Every sample begins and ends with `D`, which is Foldseek's terminal-state behaviour.
- **Near-duplicates:** a sampled 14-mer Jaccard pass over all canonical samples found:
  - 0 pairs at 0.9 or above;
  - 12 pairs at 0.7 or above, all bacterial strain orthologs (e.g. P0A372/P0A371, Mtb P9WNL8/P9WNL9);
  - 281 samples (1.7%) at 0.5 or above.

  These are distinct Swiss-Prot entries, which is acceptable natural redundancy.
- **Rights:** I fetched the Foldseek listing page myself and confirmed the CC BY 4.0 statement for the file. The scripts contain no credentials and no network code; only `download.sh` uses curl.
- **Novelty:**
  - `novelty.py --url` crashes on another recipe's URL (a tool bug), so I grepped for the host by hand: only this candidate uses it.
  - `--terms` hits only false `3di` substrings in AEMO ids.
  - `--type/--instrument/--archive` return 0/0/0.
  - Labelled `new_quantity`: the protein per-residue symbol-code modality already exists (DSSP).
- **Cosmetic leftovers, not blocking:**
  - The README caveat says "about 50 times"; the actual download-to-output ratio is about 67:1. The absolute figures in the same sentence are correct.
  - `download.sh`'s informational `kept>=1000` log line still counts isoforms (21,943). It has no effect on the output.
