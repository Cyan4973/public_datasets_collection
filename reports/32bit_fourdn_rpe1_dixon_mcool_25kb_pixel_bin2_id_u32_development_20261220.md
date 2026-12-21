# 4DN RPE-1 (Dixon lab) Hi-C cooler 25 kb pixel column index uint32 development

## Outcome

Accepted `fourdn_rpe1_dixon_mcool_25kb_pixel_bin2_id_u32`. It holds the native sparse column index (`pixels/bin2_id`) of 4DN DCIC Hi-C contact matrices (mcool / cooler v3) at 25 kb, for the rows of chr17.

This family is distinct from the two Hi-C families already accepted:

- `encode_hic_intrachrom_1mb_contact_counts_u32` holds dense 1 Mb observed counts.
- `fourdn_hct116_rad21aid_hic_pairs_positions_i32` holds bp read-pair coordinates from .pairs text, from a different lab and cell line.

This recipe keeps the CSR sparsity structure of a binned contact matrix: in each row, a dense near-diagonal cis run, then sparse trans columns, then a reset at the next row. Strict v2 rates it STRONG. The nearest family is NIST Matrix Market `row_index_u32` at fdist 0.53.

## Source and rights

- Source: 24 released 4DN DCIC mcool files of the Jesse Dixon lab (Salk) hTERT-RPE-1 dTAG-RAD21 (clones B1, B3) and dTAG-NIPBL (clones D7, A2) in situ Hi-C series. All use Arima A1/A2 and GRCh38.
  - They were located with the anonymous 4DN portal search API.
  - They are hosted in the anonymous bucket `4dn-open-data-public`.
  - Accession, size, portal md5 and S3 ETag are pinned per file in `scripts/selection.tsv`.
- Upstream size: 45,432,709,011 bytes. Range-fetched: 74,828,581 bytes (aligned 128 KiB blocks; every response must be HTTP 206 with the exact Content-Range, the pinned ETag and the exact length).
- License: the AWS Open Data Registry entry for `arn:aws:s3:::4dn-open-data-public` says: "External data users may freely download, analyze, and publish results based on any 4DN data provided here without restrictions." `download.sh` re-checks the sentence. The accepted `fourdn_hct116_rad21aid_hic_pairs_positions_i32` relies on the same statement.
- Safety: hTERT-RPE-1 is an established cell line. The selection rule excludes the Dixon-lab MCG patient PBMC / bone-marrow mcools (41 files) and the GRCm38 mouse T-cell mcools (28).

## Shape and conversion

**Natural record.** One mcool file, which is one experimental condition: 12 merged-replicate NIPBL-D7 mitotic-release time points, 6 unreplicated NIPBL unsynchronized files and 6 unreplicated RAD21 unsynchronized files. The full 25 kb tables would be about 9 GB as uint32, so each sample is the cooler-native chr17 row block `[bin1_offset[chrom_offset[chr17]], bin1_offset[chrom_offset[chr18]])` of `/resolutions/25000/pixels/bin2_id`. That is rows 99,638..102,968, in stored order, the same block for every file.

**Decode.** A pure-stdlib HDF5 reader (superblock v0, v1 object headers, v1 chunk B-trees, shuffle + deflate) performs these steps:

1. Selectively descend the chunk B-tree. The result must be exactly the contiguous chunk grid with zero filter masks.
2. Inflate each chunk to exactly 4,826 × 8 bytes, then unshuffle.
3. Crop to the span and read int64.
4. Validate, then narrow to uint32.

**Validation, all fatal:**

- Header: HDF5::MCOOL / Cooler v3, fixed 25 kb bins, symmetric-upper, nbins 123,541, GRCh38 chr1-22, X, Y lengths.
- Lattice: chrom_offset equals the cumulative ceil(length/25000).
- CSR pointer: bin1_offset is monotone, from 0 to nnz.
- Rows: every row satisfies `bin1 <= v < nbins` and is strictly increasing.
- Framing: the decoded length equals the bin1_offset difference.

**Not emitted:** count, bin1_id (not fetched), weights, other resolutions.

**Width.** Values need 17 bits, so uint32 is the smallest standard width. For the chr17 row block the upper 15 bits are constant (0x0001xxxx). This comes from the genome-wide bin index; the recipe does not pad.

## Accepted output

- Primary series: `hic_25kb_chr17_pixel_bin2_id_u32`, little-endian uint32
- Samples: 24
- Values: 39,010,905 (cis 25,528,655, trans 13,482,250)
- Bytes: 156,043,620
- Minimum sample: 23,866 values
- Median sample: 1,355,500 / 1,821,675 values (the two middle samples)
- Maximum sample: 4,083,342 values
- Value range: 99,642..123,526
- Distinct values per deep sample: about 19.4k-19.9k
- Aggregate SHA-256 of the samples concatenated in ordinal order: `8ba3399459e6f2850d3f14921e3c992f36f89123701042f2ea2461d1c4e8a96d`

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it and it passed. It re-decodes all 24 files from the cached blocks, compares byte for byte and re-validates the CSR rows.
- **build.sh:** uses only local blocks. The self-test writes to mkdtemp. There is no network code in Python.
- **Bytes** (stdlib `array('I')` over all 24 samples):
  - The high 16 bits are always 1.
  - There are about 3,200 row resets per deep file, close to the non-empty chr17 rows.
  - The +1 step share is 0.23-0.70.
  - Columns by chromosome: chr17 48-90%, chr18-22/X the rest, chrY about 0.01%. This is consistent with upper-triangle storage and a female cell line, and mitotic prometaphase samples are the most cis-dense.
  - The mode share is at most 0.1%, and there are no duplicate samples.
- **Selection:** the portal JSON lists 93 Dixon-lab mcools, of which 24 qualify, and no further file qualifies. A portal metadata probe confirmed the Arima A1/A2 enzyme on every RPE-1 experiment.
- **Rights:** I read the fetched registry yaml myself. Its License line covers the exact bucket.
- **Novelty:**
  - The stock `novelty.py` crashes on an existing malformed recipe URL. This is a tooling issue to fix separately. I used a patched copy in /tmp.
  - There are no mcool, cooler or bin2_id hits anywhere. `--type/--archive` returns 0/0/0. The nearest vocabulary entries are `chromatin_contact_matrix`, `chromatin_contact_pair_coordinates` and `sparse_matrix_entries`.
  - Strict v2 rates it STRONG at fdist 0.53, against NIST `row_index_u32`.
- **Cosmetic, not blocking:** the header comment of `verify.sh` lists a "bin1_id agreement" check, but bin1_id is never fetched. The checks the code actually runs are the ones listed above.
