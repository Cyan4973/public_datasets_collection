# CELLxGENE Kuppe et al. 2022 myocardial infarction: Visium log-normalized expression (float32)

The stored nonzero values of the log-normalized gene-expression matrix of every
10x Visium Spatial Gene Expression V1 tissue section with
`x_approximate_distribution = NORMAL` in the CZ CELLxGENE Discover collection
*Spatial multi-omic map of human myocardial infarction* (Kuppe et al.,
Nature 608, 766-777, 2022, doi:10.1038/s41586-022-05060-x). That is 27 sections
from 20 donors: 4 control, plus ischaemic (IZ), border (BZ), remote (RZ) and
fibrotic (FZ) zone samples (title prefixes such as `IZ_BZ`, `RZ_FZ` and
`GT_IZ` are kept in `sources.tsv`).

## What is collected

- **Primary series `x_lognorm_f32`**: one sample per section, holding the
  section's h5ad `X/data` array (AnnData `csr_matrix`, native IEEE float32 LE),
  byte-identical to the decoded HDF5 dataset. The values are
  `log1p(UMI count x per-spot size factor)` for each detected gene in each
  55 µm capture spot, in CSR order (spot by spot, genes in stored index order
  within a spot). Inside one spot the values sit on a discrete ladder
  `log1p(k*s)` for integer k. `s` varies continuously across spots and
  sections, so one section holds about 10^4 distinct values (26,914 in the
  RZ_P11 probe).
- **Auxiliary `x_indptr_i64`**: the CSR row pointer (4,993 values per section),
  which maps values to spots. It is alignment metadata and does not count
  toward acceptance.
- Not emitted: `raw/X` (integer UMI counts stored as float32, which would be a
  hollow width), `X/indices` (gene indices), `obs`/`var`/`obsm`, and the H&E
  images that make up most of each file.

Natural record = one Visium tissue section = one CELLxGENE dataset version =
one h5ad file. Each section has 4,992 spots, of which only the in-tissue spots
carry values (2,016 in the probe section). Expected size is about 160M values,
roughly 0.65-0.8 GB in total. The exact numbers are recorded in the manifest
after the build.

## Selection

`discover.sh` (documentation only) fetches the curation-API record of
collection `8191c283-0816-424b-9b61-c3e1d6258a77`, keeps the datasets whose
assay is exactly "Visium Spatial Gene Expression V1" with
`x_approximate_distribution == "NORMAL"` and schema 7.1.0, and pins each
file's `dataset_version_id`, size and S3 ETag (from a one-byte range GET) in
`sources.tsv`. Excluded: the Visium section RZ_P6 (ACH0021), whose
distribution is null (so its X may not share the normalization); the
snRNA-seq and snATAC-seq datasets of the same collection (different assays
and records).

## Download (range-based)

The X arrays sit in the first few MB of each 126-265 MB file. Most of the rest
is images and raw counts. `download.sh` therefore fetches only what the
parser needs:

1. runs the synthetic self-test, fetches the CELLxGENE "Contribute and
   Publish Data" docs page, and requires the Data Submission Policy CC-BY 4.0
   sentence to be present;
2. fetches the collection record and requires every pinned dataset version to
   be listed, with the same H5AD size and NORMAL distribution;
3. iterates `kuppe.py meta-plan`. Each round, every section's HDF5 walk
   (superblock → root symbol table → `X` group and its attributes → `X/data`
   and `X/indptr` headers and v1 chunk B-trees → `uns` strings) reports the
   next aligned 256 KiB block it lacks. Once the B-trees are read, it reports
   every block holding `X/data`/`X/indptr` chunks. `scripts/fetch_range.sh`
   fetches each block and requires HTTP 206, `Content-Range: bytes a-b/<pinned
   size>`, the pinned ETag and an exact length;
4. downloads one complete control file (RZ_P11, 125.9 MB);
5. `kuppe.py inventory` decodes and validates all 27 sections and checks that
   the control section's block decode equals its whole-file decode, and that
   every fetched block equals the control file's bytes at that offset.

The probe section needed 13 blocks (3.3 MB). Expected total download is about
0.3 GB including the control file.

## Decode

`scripts/h5ad_reader.py` is a pure-stdlib HDF5 reader derived from the
repository's DANDI NWB reader (`datasets/dandi_001076_.../nwb_hdf5.py`), plus
the ICON recipe's `BlockStore`/`MissingBlock` approach for sparse remote
reads. Scope: superblock v0/v1 with 8-byte offsets, v1 object headers with
continuations, symbol-table groups, attributes (including vlen strings from the
global heap), layout v3, v1 chunk B-trees, and deflate with an optional
preceding shuffle. Fletcher32 and every other filter are rejected, not
skipped. The probe files use deflate level 4 only (X/data chunk 11,583
elements). `scripts/selftest.py` hand-writes h5ad-shaped HDF5 files
(superblock v0 and v1, deflate and shuffle+deflate, int32 and int64 indptr,
two-level root B-tree, continuation blocks). It checks exact round-trips and
BlockStore fetch-loop convergence, and checks that 12 corrupted variants are
rejected.

## Checks

`download.sh`/`build.sh` reject: `X` `encoding-type` other than `csr_matrix`;
X/data not `H5T_IEEE_F32LE`; a missing or duplicate chunk or a nonzero filter
mask; indptr not framing X/data (`indptr[0]=0`, monotone,
`indptr[-1]=len(data)`, 4,993 entries); `uns/X_approximate_distribution !=
"normal"`; schema other than 7.1.0; title other than the pinned one; any
non-finite or non-positive value; more than 1% integral values (which would
mean X holds raw counts); fewer than 100 distinct values.
`verify.sh` re-decodes every section and compares bytes and sha256 (rejecting
duplicates). It also checks the index rows and manifest totals, the control
cross-check, and the log1p ladder: for every value of every non-empty spot,
`expm1(v)/expm1(min_spot)` must lie within 0.01 of an integer (worst
deviation on the probe section was 1.3e-4 over 2,016 spots).

## License

CC-BY-4.0. The CELLxGENE Discover Data Submission Policy (docs page
"Contribute and Publish Data", fetched by `download.sh`) says:

> If I choose to publish this data publicly on CELLxGENE Discover, I
> understand that (1) anyone will be able to access it subject to a CC-BY 4.0
> license, meaning they can download, share, and use the data without
> restriction beyond providing attribution to the original data
> contributor(s) …

The CELLxGENE Census README agrees: "Data in the Census are available for
re-use under the CC-BY license". Cite Kuppe et al. 2022 and CZ CELLxGENE
Discover (each dataset's citation string is in the curation API).

## Caveats

- Values are highly repetitive within a spot (most genes have count 1, so most
  of a spot's entries share one value). Deflate in the source packs X/data to
  about 0.46 bytes per value. This is a real property of normalized sparse
  expression matrices, not a decode artifact.
- Primary output is large (about 0.65-0.8 GB) because it takes the whole
  natural population of 27 sections. It is still under the 1 GB cap.
- Human tissue: de-identified per the CELLxGENE policy. Only expression values
  are kept, with no donor metadata.

## Files

`sources.tsv` (pinned sections), `discover.sh` + `scripts/discover.py`
(source resolution), `download.sh`, `build.sh`, `verify.sh`,
`scripts/kuppe.py` (recipe tool), `scripts/h5ad_reader.py`,
`scripts/fetch_range.sh`, `scripts/selftest.py`.
