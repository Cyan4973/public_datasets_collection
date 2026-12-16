# 4DN Hi-C contact-list pos1 int32 development

## Outcome

Accepted `fourdn_hct116_rad21aid_hic_pairs_positions_i32`. It holds per-read-pair Hi-C contact coordinates from 4D Nucleome DCIC contact lists of the Casellas-lab RAD21-AID HCT-116 cohesin depletion and recovery series (Vian et al., Cell 2018).

The family is distinct from the accepted `encode_hic_intrachrom_1mb_contact_counts_u32`. That recipe holds binned contact counts decoded from ENCODE `.hic` matrices. This one holds the unbinned first-mate genomic coordinate of every filtered, deduplicated ligation read pair, in native pairs order. The genomic-coordinate unit already exists at 32 bits (`gdc_ssm_position_u32`), but the 4DN source and the read-level contact-list material are new. Novelty is labelled `new_source`.

## Source and rights

- **Selection metadata:** the 4DN Data Portal anonymous search JSON (490 Casellas replicate pairs files at fetch time). It is checked by content, not by hash: `select.py check` is fatal if any pinned file vanished or changed size, md5, URL or condition.
- **Data files:** 31 `.pairs.gz` files from the anonymous `4dn-open-data-public` S3 bucket, 1,093,941,618 bytes in total. Each file is pinned by accession, URL, file_size, portal md5 and pairsqc `Total reads` in `scripts/selection.tsv`.
- **Rights:** the AWS Open Data Registry entry `4dnucleome.yaml` (ARN `arn:aws:s3:::4dn-open-data-public`) states: "External data users may freely download, analyze, and publish results based on any 4DN data provided here without restrictions." The portal's Data Usage Guidelines ask only for citation of the 4DN papers and coordinated publication. `download.sh` re-checks the registry sentence on every run.
- HCT116 is a public cancer cell line. Read IDs, strands and MAPQs are not emitted.

## Shape and conversion

Each natural record is one released replicate contact list. The rows are chosen in three steps:

1. **Filter.** Keep files from the Casellas lab with the RAD21-AID HCT116 biosource, in situ Hi-C, MboI, `HiC Processing Pipeline - v0.3.0`, `contact list-replicate`, GRCh38, released. This gives 168 files in 31 conditions.
2. **Exclude duplicates.** The 2018 copies of the same reads and the combined files are left out.
3. **Pick one per condition.** For each condition, keep the file with the smallest `(file_size, accession)`.

`pairs.py` inflates the BGZF members with zlib (CRC-checked) and validates the header: format, `#sorted`, `#shape`, `#columns`, and a `#chromsize` set equal to GRCh38 chr1-22, X, Y. It also validates every row: field count, chromosome set, range, block order, in-block sort, karyotypic upper triangle, and the BGZF EOF block. It writes column 3 (`pos1`) as little-endian int32 in file order. `pos2` is parsed and validated but not emitted, because Strict v2 measured it as a clone of `eht_visibility_weight_f32` / `lat_photon_energy_f32` (fdist 0.096, d_bf 0.024, best ratio 1.21).

## Accepted output

- **Source files:** 31 (one per condition), 1,093,941,618 bytes
- **Primary series:** `hic_contact_pos1_i32` (int32, little-endian)
- **Primary samples:** 31
- **Primary values:** 73,803,330
- **Primary bytes:** 295,213,320
- **Values per sample:** minimum 1,081,987, median 1,853,378, maximum 5,157,760
- **Blocks:** every file has all 300 chromosome-pair blocks
- **Intra-chromosomal rows:** 61.1-81.4%
- **Pair types:** only UU/UR/RU
- **Row counts:** 31/31 files have a row count equal to the portal pairsqc `Total reads`
- **Strict v2:** verdict OK.
  - The nearest family is `tr_ood:zenodo_marine_dom_mz_f32` at fdist 0.314 (d_bf 0.029, c_top3 0.044; separated by fdist alone).
  - Best depth-3 ratio is 2.16 (`zl.delta_int`); production gap is -2.55%.
  - No redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself: exit 0, 31/31 files re-derived byte-exact by the independent `gzip`-module parser, sha256, min/max and pairsqc row counts all matching, 0 failures. `build.sh`, `verify.sh` and `pairs.py` have no network calls; no credentials appear anywhere in the recipe.
- **Bytes:** I read 6 samples with `array('i')`/`struct`.
  - Values run from about 1.0e4 to 2.4895e8, with 87-91% above 2^24, so the width is honest.
  - Each sample has exactly 299 resets (300 blocks), median within-block delta 1.0-3.2 kb, and 94-99.5% distinct values.
  - The top repeated value, 32,916,254 (at most 3% of one sample), traced to a real low-MAPQ artifact hotspot at chr2:32,916,254 in the source rows. It is native, not a fill value.
  - The 31 selected files have unique experiment accessions.
- **Rights:** I opened the registry YAML (local copy and live) and the 4DN portal Data Usage Guidelines static section. The grant covers the exact bucket.
- **Novelty:**
  - `novelty.py` on both host URLs with distinctive terms returns no local, registry, ledger or downstream match beyond ENCODE Hi-C binned counts.
  - `--type/--instrument/--archive` return 0/0/0.
  - In the vocabulary, the closest category is `genomic_positions` (GDC, KEGG), which is not a byte clone: d_bf 0.90 against `gdc_ssm_position_u32`.
- **Caveats (documented, not blocking):**
  - Picking the smallest replicate per condition favours lower-depth libraries.
  - pos1 is a sawtooth of 300 sorted runs per sample.
  - The portal JSON is content-checked rather than hash-pinned.
