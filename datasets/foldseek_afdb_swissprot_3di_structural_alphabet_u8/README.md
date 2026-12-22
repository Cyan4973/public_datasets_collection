# Foldseek AFDB Swiss-Prot 3Di structural-alphabet codes (uint8)

This recipe gives one uint8 sample per canonical AlphaFold DB v6 Swiss-Prot
predicted protein structure with at least 1,000 residues (UniProt isoform
models excluded). A sample is that protein's
Foldseek **3Di** string. 3Di is a learned 20-state structural alphabet. Each
residue's letter encodes the local backbone geometry of residue *i* together
with that of its spatially nearest residue *j*: the tertiary interaction,
quantized by a VQ-VAE. Foldseek stores one ASCII byte per residue, using the
letters `ACDEFGHIKLMNPQRSTVWY` (bytes 65..89). These bytes are emitted
unchanged, with no remap, as in the accepted DSSP code recipes.

## Source

- `https://foldseek.steineggerlab.workers.dev/afdb_swissprot.tar.gz`: the
  pre-built database that `foldseek databases Alphafold/Swiss-Prot` downloads.
  - Uploaded Tue, 07 Oct 2025 11:39:42 GMT.
  - etag `"8df3daa78179a1e5911701eb2b97e7d3-186"`.
  - 1,557,648,318 bytes, sha256 `2ae623b9...4c73d35`.
  - `afdb_swissprot.version` reads `v6<TAB>2025_03`, i.e. AFDB v6 with
    UniProt 2025_03. Lookup names are `AF-<acc>-F1-model_v6` for the 550,129
    canonical entries and `AF-<acc>-<n>-F1-model_v6` for the 40,054 UniProt
    isoform models.
- License: the listing page states "All files are available under a Creative
  Commons Attribution 4.0 International License." (CC BY 4.0). AlphaFold DB
  itself is also CC BY 4.0.

## Download

`download.sh` does the following:

1. Checks the HEAD response: size, etag and last-modified must match the pins.
2. Fetches the tarball with resumable curl (`-C -`, stall-based abort, no
   `--max-time`). The Cloudflare front end sometimes ignores Range on a cache
   MISS. If curl then refuses to resume (rc 33/36), the script restarts from
   byte 0.
3. Checks the tarball's sha256.
4. Streams the tarball (`tarfile` `r|gz`, member order not assumed) and writes
   only these six members to `downloads/<id>/members/`:
   - `afdb_swissprot_ss`: the 3Di strings, 218,602,219 B
   - `afdb_swissprot_ss.index` and `afdb_swissprot.index`: identical files
   - `afdb_swissprot_ss.dbtype` and `afdb_swissprot.dbtype`: both `00000000`
   - `afdb_swissprot.lookup`: MMseqs key to AF model name

   Each member is checked against a pinned size and sha256. The `_ca`
   coordinates, `_h`, aa, `_taxonomy` and `_mapping` members are never written.
5. Deletes the tarball (`KEEP_TARBALL=1` keeps it).

The peak disk use is about 1.83 GB.

## Decode (build.sh)

1. Both dbtypes must be 0: an MMseqs sequence DB with no extended flags, so no
   zstd compression. A compressed variant is refused rather than guessed.
2. `afdb_swissprot_ss.index` must equal `afdb_swissprot.index` exactly (same
   keys, offsets and lengths). This guarantees that each 3Di string has the
   same length as its amino-acid sequence. Keys must be strictly increasing,
   and entries must be contiguous and cover the whole data file.
3. For each index row `(key, offset, length)`, the script slices the data file,
   requires the trailing `\n\0`, strips it, and requires that every byte is in
   the 20-letter alphabet. No `X` occurs in this snapshot.
4. Only canonical entries are kept: the lookup name must match
   `^AF-([A-Z0-9]+)-F1-model_v6$`, with no `-<n>` isoform suffix.
5. Canonical entries with 1,000 or more residues are kept: 16,821 of 590,183.
   This is the whole qualifying population, with no subsampling. The output is
   `samples/<id>/foldseek_3di_state_u8/<accession>.u8`, written in key order.

UniProt isoform models are excluded because the isoforms of one gene are
near-duplicate 3Di strings of the canonical entry, and keeping them would
represent one gene many times. There are 40,054 of them, and 5,122 have
1,000 residues or more (4,860 of those alongside a kept canonical entry). For
example, P05661's 25 isoform models differ from its 1,962-residue canonical
string at only 107-178 positions (91-95% identical). `build_stats.json`
records `entries_canonical_kept` = 16,821 and `entries_isoform_skipped` =
5,122.

The 1,000-residue cut is the same rule the PDB-REDO DSSP recipe uses. It keeps
whole natural records above the 1,000-value median floor. Shorter proteins are
not concatenated.

## Realized output

These figures come from the build on the pinned inputs.

| quantity | value |
|---|---|
| samples | 16,821 |
| primary bytes | 23,308,403 |
| sample length | min 1,000, median 1,272, max 2,699 residues |
| duplicates | 0 byte-identical samples |
| pooled state shares | `D` 28.4%, `V` 18.0%, `P` 8.1%, `L` 7.4%, `S` 7.2%, ... |
| order-0 entropy | 3.50 bits |
| order-1 entropy | 2.77 bits |
| repeat of previous symbol | 39% |

The share of `D` is high because long proteins often contain large
low-confidence, disordered AlphaFold regions. These encode as long `D` runs.
296 samples are more than 80% a single state. They are kept: they are genuine
records and the selection is length-only.

## Verify

`verify.sh` re-derives every sample independently. It reads with seek, uses
its own index and lookup parsing, and checks the members' sha256 again. It
compares bytes, sha256 and min/max for every sample. It applies the
canonical-only rule independently (accessions containing `-` are skipped) and
fails if two samples share a base accession. It rejects samples with
fewer than 2 distinct states, a pooled top-state share of 0.8 or more, fewer
than 15 distinct states pooled, more than 5% byte-identical samples, and below-floor
output. It also checks that the manifest's `sample_count` and
`total_size_bytes` match the output.

## Novelty and nearest families

- **Grep checks:** `novelty.py` crashes on a URL in another recipe ("Invalid
  IPv6 URL"), so the checks were done by hand. No `foldseek`, `3di` or
  `structural_alphabet` match turns up in `datasets/*/manifest.toml` or
  `attempts/dataset_status.tsv`. The only `foldseek` row in
  `pipeline/candidates.tsv` is this candidate.
- **Related AlphaFold recipes:** `alphafold_db_v6_long_protein_plddt_centi_u16`
  and `alphafold_db_pae_matrices_f32` use different AFDB files (mmCIF/JSON)
  and different quantities.
- **Strict v2 V2-feature pre-check:** this was run on the author-phase dry-run samples (isoforms still included at that point)
  against the 8-bit library (729 families). The nearest families are:
  - `pfam_seed_alignments_u8` at fdist 0.365
  - `proteins_u8` (downstream amino-acid letters) at 0.693
  - `ncbi_refseq_viral_genomes_u8` at 0.70
  - the mdCATH and PDB-REDO DSSP code families at 0.91 and 0.93

  All are far above the 0.15 clone threshold. `gate.py` was rerun on the
  canonical-only output.

## Caveats

- The values are nominal symbols. The precedents are the accepted DSSP and
  sequence-symbol u8 families.
- The download is about 50 times larger than the output (1.56 GB for 23 MB).
  No leaner source of per-entry 3Di strings exists.
