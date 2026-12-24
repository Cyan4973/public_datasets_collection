# 10x Genomics scATAC / Multiome-ATAC fragment start uint32: development report

## Outcome

Accepted `tenx_cellranger_atac_chr22_fragment_start_bp_u32`. It holds the native 0-based, Tn5-adjusted start coordinate of every barcoded ATAC fragment that Cell Ranger called on chr21 and on chr22. Coverage is all 14 publicly reachable human 10x Genomics single-cell ATAC and Multiome datasets processed with Cell Ranger ATAC 2.0.0/2.1.0 or Cell Ranger ARC 2.0.0 against GRCh38-2020-A.

The family is new content in the established sorted-genomic-coordinate modality (`new_content_same_modality`). The existing 32-bit members are Hi-C pos1, rice VCF POS, Ensembl exon starts, 2bit softmask starts and GDC SSM positions. What sets this family apart is Tn5 insertion pile-up at accessible chromatin: 27-66% of consecutive starts are equal. Because of that, Strict v2 puts every existing genomic-position family beyond fdist 0.80.

It is also distinct from the two accepted 10x recipes, which use other products and quantities: Chromium 3' UMI counts u16 and Xenium transcript QV f32.

## Source and rights

- Source: the official 10x Genomics CDN, `https://cf.10xgenomics.com/samples/{cell-arc/2.0.0,cell-atac/2.0.0,cell-atac/2.1.0}/<name>/<name>[_atac]_fragments.tsv.gz` plus `.tbi`.
- Pinning:
  - Object size and ETag per file; `.tbi` size and MD5.
  - Byte span and span SHA-256 for all 14 files in `scripts/datasets.tsv`. Every pin is fatal on mismatch.
- License: CC BY 4.0.
  - Each of the 14 dataset pages says "This dataset is licensed under the Creative Commons Attribution 4.0 International (CC BY 4.0) license." in the dataset-specific body, next to the key metrics and Cell Ranger product fields.
  - Each page links its exact fragments.tsv.gz URL.
  - The live pages sit behind a browser checkpoint, so the recipe checks pinned Wayback `id_` snapshots dated 2026-05-19 to 2026-08-18. The accepted Xenium recipe does the same.
- Safety: no credentials. Only start coordinates are emitted; cell barcodes, fragment ends, duplicate counts and sequences are not.

## Shape and conversion

- Natural record: one chromosome block of one coordinate-sorted, BGZF-compressed, tabix-indexed fragment file.
- Scope: whole files are 0.11-3.55 GB gz, about 0.4-1.2 GB as u32 starts. The recipe therefore downloads only the contiguous chr21+chr22 BGZF span, using the `.tbi` virtual offsets.
- Build (decoder A):
  - Walks the BGZF blocks with explicit CRC32/ISIZE checks.
  - Cuts each chromosome exactly at its tabix virtual offsets.
  - Requires every row to have 5 fields, the expected chromosome, `0 <= start < end <= chromosome length`, count >= 1, a barcode ending in `-1`, and non-decreasing starts.
  - Requires the row count to equal tabix `n_mapped`.
  - Writes column 2 as little-endian uint32 in file order.
- Excluded:
  - Mouse and human+mouse (hgmm) datasets.
  - Paths that return 403.
  - ARC 1.0.0 reprocessings, which duplicate the same libraries.
  - Cell Ranger ATAC 1.x outputs.

## Accepted output

- Datasets: 14 (8 ARC 2.0.0 Multiome, 4 ATAC 2.0.0, 2 ATAC 2.1.0)
- Primary samples: 28 (dataset × {chr21, chr22})
- Primary values: 85,757,832
- Primary bytes: 343,031,328
- Minimum sample: 118,931 values (atac_pbmc_500_nextgem chr21)
- Median sample: 2,784,663 values
- Maximum sample: 7,479,830 values (10k_PBMC_Multiome_nextgem_Chromium_Controller chr22)
- Downloaded spans: 868,408,065 bytes (3.65-113.98 MB per file), plus 14.6 MB of `.tbi` and 3.9 MB of page snapshots
- Value range: chr21 5,027,031-46,699,972; chr22 10,510,483-50,808,455 (26 bits)
- Strict v2:
  - Verdict STRONG.
  - Own best ratio 8.58 (top op `zl.range_pack`); gap -1.43%.
  - Nearest neighbour `macrostrat_unit_t_age_f32` at fdist 0.558.
  - No redundant, sibling-clone, fill or interleave warnings.

## Judge checks

- **Gate:** `python3 tools/autocollect/gate.py staging/<id>` returned PASS with no warnings.
- **Verify:** `bash staging/<id>/verify.sh` returned `verify_ok samples=28 bytes=343031328`.
  - It uses an independent gzip-member decoder with meta-pseudo-bin offsets and a full-coverage regex.
  - It byte-compares every sample and enforces the pinned range SHA-256.
  - `build.sh` reads only local `.tbi` and range files. `frag.py` makes no network calls.
- **Bytes** (stdlib `array('I')`, all 28 samples):
  - 0 negative deltas; all values inside chromosome bounds.
  - Zero-delta fraction 0.271-0.661, median delta 0-11 bp, p99 delta 58-4,627, max delta about 0.4-2.57 Mbp.
  - Byte 3 is non-zero for most values (max 50.8M is above 2^24), so u32 is the honest width and nothing fits in u16.
- **Near-duplicates:** distinct-start Jaccard is 0.262 for Multiome X vs Controller and 0.238 for ATACv2 X vs Controller. That is close to X vs pbmc_unsorted_10k (0.250) and PBMC vs brain (0.184), so these are distinct libraries whose overlap comes from shared peaks.
- **Rights:** I opened all 14 downloaded snapshots. Each has the CC BY 4.0 sentence in the dataset body and a link to its exact fragments URL. The download log shows `license_ok` for all 14.
- **Novelty:**
  - `novelty.py --terms` found no fragment, scATAC or multiome family; `--type/--instrument/--archive` returned 0/0/0.
  - `novelty.py --url` crashes on an existing corpus URL ("Invalid IPv6 URL"), a tool bug. I grepped manifests for `10xgenomics` instead: only the UMI-count and Xenium recipes match.
  - The vocabulary shows the `genomic_positions` and `chromatin_contact_pair_coordinates` groups at 32 bits, so this is labelled `new_content_same_modality`, not `new_quantity`.
- **Cosmetic notes, not blocking:**
  - The dataset id says `chr22`, but the recipe also covers chr21. The manifest name and description are accurate.
  - The README and manifest say values "use the three low bytes". In fact they need 26 bits, so byte 3 holds 0-3.
  - Biological diversity is modest: 10 of the 14 datasets are PBMC.
