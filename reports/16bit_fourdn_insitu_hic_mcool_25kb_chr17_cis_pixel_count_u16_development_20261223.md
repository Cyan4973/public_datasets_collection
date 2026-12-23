# 4DN in situ Hi-C 25 kb chr17 cis pixel-count uint16 development

## Outcome

Accepted `fourdn_insitu_hic_mcool_25kb_chr17_cis_pixel_count_u16`.

The recipe collects raw contact counts from 4DN DCIC in situ Hi-C contact matrices:
- the native cooler `pixels/count` column, unbalanced (normalization none);
- restricted to the chr17 x chr17 intra-chromosomal block at 25 kb;
- in stored CSR order: row bin1 ascending, then bin2 ascending from the diagonal.

This is the first 16-bit Hi-C contact-count family (`new_content_same_modality`). It differs from the neighbouring Hi-C families as follows:
- `encode_hic_intrachrom_1mb_contact_counts_u32` holds dense 1 Mb ENCODE/Juicer matrices at 32 bits.
- `fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32` uses the same archive and format, but a different column (the bin index) and disjoint files (Dixon lab).
- `fourdn_hct116_rad21aid_hic_pairs_positions_i32` holds .pairs coordinates from Casellas-lab HCT116 RAD21-AID files.

## Source and rights

- Source: the 4D Nucleome Data Portal search API (485 released GRCh38 in situ Hi-C mcools on 2026-12-22) and the anonymous `4dn-open-data-public` S3 bucket.
- Selection: in situ Hi-C, processed by 4DN DCIC, GRCh38, "merged replicates", file size >= 1 GB, one file per (lab, biosource, condition), the most recently created.
  - Excluded: the Dixon and Casellas labs, every AID-tagged RAD21 biosource, primary donor tissue and non-crosslinked conditions.
  - Also excluded: any accession named in the two accepted 4DN recipes.
- Pinned: 77 files (456,383,018,913 bytes upstream), each with accession, URL, size, portal md5, S3 ETag and date_created.
- License: the AWS Open Data Registry entry for `arn:aws:s3:::4dn-open-data-public` reads "External data users may freely download, analyze, and publish results based on any 4DN data provided here without restrictions." `download.sh` re-fetches the entry and requires this sentence.

## Shape and conversion

`download.sh` range-fetches aligned 128 KiB blocks: the HDF5 metadata, the `/resolutions/25000` chroms and indexes, and the `pixels/bin2_id` and `pixels/count` chunks covering the chr17 row block. Each response must be HTTP 206 with the exact Content-Range, the pinned ETag and the exact length. The realized download is 759,696,847 bytes.

A pure-stdlib HDF5 reader, the same reader as the accepted bin2_id recipe, decodes the shuffle+deflate chunks and checks:
- the cooler v2/v3 header;
- the GRCh38 chr1-22,X,Y lattice (nbins 123,541);
- the bin1_offset CSR framing;
- the dtypes: bin2_id int64, count int32 (a float count aborts);
- upper-triangle storage and counts >= 1.

For each chr17 row (bins 99,638..102,968), the leading pixels with bin2 < 102,969 form the cis prefix. Their counts are written as little-endian uint16, one sample per file.

Files are skipped whole, never repaired:
- 24 `skip_duplicate_pixels` (cooler 0.8.3/0.7.6 coarsening artifact);
- 7 `skip_unsorted_rows` (cooler 0.7.6);
- 0 `skip_overflow` (the largest count of any file is 37,787);
- 0 `skip_hollow`.

Every cooler 0.9.3 file is kept (40 of 40), plus 6 of 25 cooler 0.8.3 files. No cooler 0.7.6 file is kept. Every Ren and Lis file is skipped.

## Accepted output

- Pinned files: 77. Kept: 46 (Bruneau 17, Lieberman Aiden 11, Dekker 7, Rowland 4, Zhong 4, Cremins 2, Huangfu 1).
- Primary samples: 46
- Primary values: 64,064,418
- Primary bytes: 128,128,836 (uint16, little-endian)
- Minimum sample: 614,410 values (4DNFIFBPTHCU)
- Median sample: 1,315,284.5 values
- Maximum sample: 2,396,565 values (4DNFITGIC2J8)
- Per-sample max count: 325 to 21,653; values >= 256: 357,202 (0.558%)
- Share of 1s: 0.6053 (0.454-0.734 per sample); Strict v2 mode_share 0.742
- Depth (cis sums): 1,590,241 to 61,915,467
- Aggregate SHA-256 of the sample files in sorted order: `4e8cd45e5e26f762380f7837e0b96fb877dae0ba17fc66f60ca3db928340926b`
- Strict v2: OK. The nearest family is `tenx_chromium_3p_v3_filtered_umi_counts_u16` (fdist 0.284, d_bf 0.042, c_top3 0.042). Gap +3.83%, best_bf 7.16, top op `zl.range_pack`.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: I ran it myself; exit 0 in 115 s. It re-decoded all 77 files, cross-checked the cis extraction by a second method, matched the samples value for value, and re-derived every skip status.
- Bytes (stdlib `struct`/`array`):
  - Five samples show the per-row structure: a diagonal restart (hundreds to thousands) decaying to runs of 1-2, with about 3,000-3,300 restarts per sample for 3,331 rows.
  - Every sample's maximum is >= 256, so the u16 width is neither widened nor hollow.
  - There are no duplicate samples.
- Independence: I decoded the (row, bin2) coordinates for 9 sibling-condition pairs (Bruneau day-20 vs day-23 genotype series, Bruneau atrial vs WT, Dekker DpnII vs HindIII, Zhong control vs treatment, Aiden tethered vs untethered, Rowland WT vs KO).
  - 42-68% of the smaller map's pixels exceed the larger map's count, and 35-54% are absent from it.
  - So no sample is a subset or re-processing of another.
- Overlap: the 56 accessions named in the accepted 4DN recipes and the 77 pinned here have an empty intersection.
- Rights: I read the registry YAML (cached and live). It covers the exact bucket. No credentials appear in any script.
- Novelty: `novelty.py` (URLs, terms, `--vocabulary`, `--type/--instrument/--archive`).
  - The only chromatin_contact_matrix family is ENCODE 1 Mb uint32.
  - The only same-archive family is the 4DN bin2_id recipe (different column, disjoint files).
  - There is no 16-bit Hi-C entry in the downstream corpus.
- Residual caveats:
  - 40% of the pinned files are skipped by the conservative structural rules.
  - 17 of 46 samples share the Bruneau WTC-11 background; they are independent experiments.
  - The cause of the duplicate pixels was confirmed with bin1_id on one file only. It does not affect kept samples, which are strictly sorted.
  - In `verify.py`, the status-mismatch error path references an undefined `mx` in the skip branches. It is cosmetic: it is reached only on failure.
