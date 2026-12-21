# 4DN RPE-1 (Dixon lab) Hi-C mcool, 25 kb: chr17 row block of pixels/bin2_id (uint32)

The sparse column index of Hi-C contact matrices. A cooler stores a matrix as
a pixel table (`bin1_id`, `bin2_id`, `count`) sorted by `(bin1, bin2)`, with
a CSR row pointer `indexes/bin1_offset`. This recipe collects `bin2_id`, the
genome-wide 25 kb bin number of the second locus of every non-zero contact,
for the rows (`bin1`) of one fixed chromosome, chr17, in stored order. It
takes these from every released 4DN DCIC mcool of the Jesse Dixon lab (Salk)
hTERT-RPE-1 dTAG-RAD21 / dTAG-NIPBL degron in situ Hi-C series.

## What is collected

- **Primary series `hic_25kb_chr17_pixel_bin2_id_u32`**: one sample per mcool
  file (one experiment condition). Each sample holds the elements
  `[bin1_offset[chrom_offset[chr17]], bin1_offset[chrom_offset[chr18]])` of
  `/resolutions/25000/pixels/bin2_id`, stored as int64 and narrowed
  losslessly to little-endian uint32.
- Structure inside a sample: each chr17 row (bins 99,638..102,968) gives a
  strictly increasing run. The run starts at or near the diagonal
  (`bin2 >= bin1`), continues as a dense cis run through the rest of chr17
  (unit steps are common), then becomes sparse trans columns on chr18-22 and
  chrX. The next row then restarts near its own diagonal. The matrix is stored
  as the upper triangle (`storage-mode = symmetric-upper`), so chr17 rows
  only reach higher-numbered chromosomes. This is the native cooler storage,
  not a selection by the recipe. RPE-1 is female, so chrY columns are
  essentially absent.
- Values lie in 99,638..123,540 (17 bits). uint32 is the smallest standard
  width that holds them, so the two upper bytes are constant for this row
  block. That is intrinsic to a genome-wide 25 kb bin index; the recipe does
  not pad.
- Not emitted: `count`, which mostly fits 16 bits and is a different
  quantity; `bin1_id`, which the CSR pointer makes redundant (it is not
  fetched at all; each pixel's row follows from `bin1_offset`); balancing weights; other resolutions and
  other chromosomes' rows.

## Why one chromosome row block

The full 25 kb pixel tables hold 1.4M-245M pixels per file, about 2.3G pixels
or ~9 GB as uint32 over the 24 files, and the files total 45.4 GB. Rule 7
needs a coherent bounded subset that can be fetched directly. The cooler
format gives one natively: `indexes/chrom_offset` maps a chromosome to its
bin range and `indexes/bin1_offset` maps that to a contiguous pixel range. A
chromosome's row block is therefore an addressable unit of the stored matrix.
It is not a tile cut by the recipe. The same chromosome is used for every
file. chr17 is a mid-sized autosome. It gives about 27k values in the
shallow files and 1-3.9M values in the deep files, about 0.15 GB in total.
chr19 would give about 85 MB and chr1 more than 1 GB. Probe measurements
(2026-12-20):

| file | upstream size | 25 kb nnz | chr17 pixels | fetched |
|---|---|---|---|---|
| 4DNFIVU4WL2H (NIPBL D7 unsync 24 h DMSO) | 71 MB | 1,386,684 | 26,786 | 1.3 MB |
| 4DNFI13QP61U (RAD21 B1 unsync 24 h DMSO) | 1.34 GB | 65,615,896 | 1,021,211 | 2.8 MB |
| 4DNFI8O77O5D (NIPBL D7 mitotic 8 h DMSO) | 4.31 GB | 245,412,472 | 3,891,036 | 5.4 MB |

Realized output (build 2026-12-20): 24 samples, 39,010,905 values,
156,043,620 bytes, median 1,821,675 values per sample. The six shallow
unreplicated dTAG-NIPBL unsynchronized files give 23,866-26,786 values each
(about 96-107 KB). The 18 deeper files give 0.84M-4.08M values each. The
download was 74,828,581 bytes.

## Selection (scripts/selection.tsv)

Rule (`qualifies` in `scripts/fourdn_mcool.py`), applied to the portal search
JSON:

- experimental_lab "Jesse Dixon, SALK"
- biosource starts with "dTAG-" and contains "hTERT-RPE-1"
- experiment_type "in situ Hi-C", processed by "4DN DCIC, HMS"
- GRCh38, file_type "contact matrix", status released

This gives 24 files, one per (biosource, condition). The pipeline (workflow
run of 4DNFIVU4WL2H) is hi-c-processing-pairs 0.3.0, and the mcools report
`generated-by = cooler-0.9.3`.

- 12 dTAG-NIPBL clone D7 mitotic-release time points (0, 30, 60, 90, 120 min,
  8 h; DMSO and dTAG-v1), "merged replicates", 2.3-4.3 GB each.
- 6 dTAG-RAD21 clones B1/B3 unsynchronized (24 h DMSO, 4 h and 24 h dTAG-v1),
  unreplicated, 1.1-1.7 GB.
- 6 dTAG-NIPBL clones D7/A2 unsynchronized (same three treatments),
  unreplicated, shallow (69-75 MB).

No condition has both per-replicate and merged mcools, so no reads are
collected twice. `check-portal` fails if two pinned files share a condition.
Excluded: WTC-11 (4DNFIUMP8ZZ6, used only during scouting), other labs, the
Dixon-lab b-ALL patient PBMC and bone-marrow mcools (human-subject
material), and the GRCm38 mouse T-cell mcools (different lattice).

Homogeneity: one lab, one parental cell line, one assay (in situ Hi-C, Arima
A1/A2), one DCIC pipeline, GRCh38, and one 25 kb lattice of 123,541 bins
(identical chrom_offset in every file, checked). Each sample has the same
row range. Sequencing depth differs about 60-fold between the shallow
unsynchronized NIPBL files and the deep mitotic files. Depth changes the row
density and the cis/trans mix (mitotic samples carry relatively more trans
contacts). It does not change the lattice, the units or the generation
process.

## Download (range-based, curl only)

`download.sh`:

1. runs the synthetic self-test;
2. fetches the AWS Open Data Registry entry and requires the 4DN License
   sentence;
3. fetches the portal JSON and requires every pinned file to still qualify
   with the same size, md5, URL, biosource, condition and replicate_info;
4. checks liveness with a one-byte range GET;
5. iterates `fourdn_mcool.py meta-plan`. Each round, every file's HDF5 walk
   reports the aligned 128 KiB blocks it lacks. The walk goes superblock →
   `/resolutions/25000` attributes → chroms/indexes/pixels dataset headers →
   chroms and index chunks → a *selective* descent of the `bin2_id` chunk
   B-tree limited to the chr17 span → the covering chunk
   blocks. `scripts/fetch_range.sh` requires HTTP 206, `Content-Range: bytes
   a-b/<pinned size>`, the pinned S3 ETag and an exact length. Python never
   touches the network;
6. runs `fourdn_mcool.py inventory`, which decodes and validates every file
   and writes `inventory.tsv`.

The expected fetch is about 0.1 GB: 1-6 MB per file, about 14-24 rounds.

## Decode and validation

`scripts/mcool_h5.py` is a pure-stdlib HDF5 reader. It is copied from the
cellxgene_kuppe recipe's `h5ad_reader.py`, which comes from the DANDI NWB
reader and the ICON BlockStore. It covers superblock v0, v1 object headers,
symbol-table groups, attributes and v1 chunk B-trees, with filters
shuffle(2)+deflate(1) only. It adds `chunks_in_range` (selective B-tree
descent, which must return exactly the contiguous chunk grid of the span),
`read_range_1d` and fixed-length-string reading. `scripts/selftest.py` writes
cooler-shaped HDF5 files byte by byte, with two-level chunk B-trees. It
checks every span byte-exactly and the BlockStore loop, and rejects 11
corrupted variants.

Checks per file, all fatal:

- Header: format HDF5::MCOOL / HDF5::Cooler v3; fixed 25 kb bins;
  symmetric-upper; nbins 123,541; chr1-22,X,Y with the GRCh38 lengths.
- Lattice: chrom_offset equals the cumulative ceil(length/25000).
- CSR pointer: bin1_offset is monotone, from 0 to nnz.
- Dtypes: pixel columns are int64.
- Rows: every chr17 row satisfies `bin1 <= v < nbins`, and the values are
  strictly increasing.
- Framing: the decoded span length equals the bin1_offset difference.
- Degeneracy: at least 1,000 values and 100 distinct values.

`verify.sh` re-decodes every file from the blocks and compares the samples
byte for byte. It re-validates the stored uint32 stream against the CSR
pointer, checks the index rows, that min/max come from the stored uint32
values, that no two samples are identical, and the manifest totals.

## License

The AWS Open Data Registry entry for `arn:aws:s3:::4dn-open-data-public`
says: "License: External data users may freely download, analyze, and
publish results based on any 4DN data provided here without restrictions."
The accepted `fourdn_hct116_rad21aid_hic_pairs_positions_i32` recipe relies
on the same statement. 4DN asks to be cited (see manifest).

## Relation to existing families

- `fourdn_hct116_rad21aid_hic_pairs_positions_i32`: different files (Casellas
  HCT116 .pairs text) and a different quantity (bp coordinate of each read
  pair).
- `encode_hic_intrachrom_1mb_contact_counts_u32`: dense 1 Mb count matrices.

This recipe is the first sparse contact-matrix column-index stream, from a
binary cooler/HDF5 source.
