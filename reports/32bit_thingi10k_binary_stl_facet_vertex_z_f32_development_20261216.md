# Thingi10K binary STL facet-vertex Z float32: development report

## Outcome

`thingi10k_binary_stl_facet_vertex_z_f32` is accepted. It emits the native float32 vertex Z coordinates of every facet in raw binary STL triangle soups. The files are the permissively licensed subset of Thingi10K (Q. Zhou and A. Jacobson, 2016): 3D-printing models featured on Thingiverse.

This is new content in a known modality. Mesh vertex float32 coordinates already exist as `modelnet10_off_mesh_vertices_f32` locally and `modelnet10_mesh_vertices_f32` downstream. Both are indexed vertex arrays with x/y/z interleaved, and both are ModelNet CAD models.

Thingi10K differs in two ways:
- **Unindexed triangle soup.** Each vertex repeats once per incident facet.
- **Exact planes.** CAD tessellation puts many vertices on a few exact planes.

Strict v2 measures the family as STRONG:
- The nearest family is `modelnet10_mesh_vertices_f32` (fdist 0.373, d_bf 0.28, c_top3 0.39), which is not a clone.
- The production model loses 13.3% against the bruteforce oracle on this material.

## Source and rights

- **Source.** Hugging Face dataset `Thingi10K/Thingi10K`, pinned at commit `2d5d3b2f3cd3711028ad75b12788c13b25559ec6`.
  - The files are individual `raw_meshes/<file_id>.stl` LFS objects, each with a pinned size and sha256.
  - Two metadata CSVs are also pinned:
    - `input_summary.csv`: 1,847,537 B, sha256 `191e0f8c…`
    - `contextual_data.csv`: 240,499 B, sha256 `0f1dd2c6…`
  - The 9.6 GB tarball is not used.
- **Licenses.** The README states that individual objects fall under a variety of licenses and lists the counts. It has no dataset-level license. Per-file labels come from `input_summary.csv` and must agree with the per-thing `contextual_data.csv` label.
  - Realized: CC BY-SA 322, CC BY 196, CC Public Domain Dedication 7, Public Domain 10.
  - Excluded: NC, ND, GPL/LGPL and unknown.
- **Attribution.** Each index row carries `file_id`, `thing_id`, `license`, `author` and the Thingiverse thing URL, and the README states the share-alike condition.
  - File 314001 has an empty upstream Author. Its thing name reads "by mrigs" and its thing URL is kept.

## Shape and conversion

- **Natural record.** One Thingiverse model file, i.e. one printable part.
- **Selection.** Deterministic, in `scripts/discover.py` and pinned in `sources.tsv`:
  1. Permissive license in both metadata files.
  2. Binary STL whose LFS size equals `84 + 50n`.
  3. At least 1,000 facets and at most 3,000,000 bytes.
  4. The lowest file id per thing that passes an 84-byte header range check.
  5. sha256 deduplication.
- **Conversion.** For each 50-byte `'<12fH'` facet record, bytes [20:24], [32:36] and [44:48] (v1.z, v2.z, v3.z) are copied verbatim in facet order. There is no numeric conversion.
  - Normals, X/Y, the attribute word and the header are not emitted.
  - Z is the single representative component, so the series is not interleaved and has no sibling clones.
- **Units.** STL has no unit field. Values are model units, predominantly millimetres, and are not rescaled.

## Accepted output

| Item | Value |
|---|---|
| Selected files | 535 |
| Emitted samples | 535 |
| Excluded (NaN/Inf or constant Z) | 0 |
| Primary values | 21,213,777 |
| Primary bytes | 84,855,108 |
| Smallest sample | 3,000 values |
| p10 sample | 4,500 values |
| Median sample | 23,706 values |
| p90 sample | 104,268 values |
| Largest sample | 179,520 values |
| Mesh bytes downloaded | 353,607,890 |
| Top-value share per file | median 0.061, p90 0.393, max 0.608 (no file at or above 0.8) |

## Judge checks

- **gate.py.** PASS with no warnings.
- **verify.sh.** I ran it myself and it passed: samples=535, values=21,213,777, bytes=84,855,108. The scripts have no network I/O, and no credentials appear anywhere in the recipe.
- **Bytes.** Decoded with struct across random and extreme samples.
  - **Values look genuine.** CAD values such as 2.54, 4.5, 0.2 and 0.75 appear, with trailing-zero mantissas on tessellated parts and dense low-order mantissas on organic meshes. There are 495,097 +0.0, 825 -0.0, 0 subnormals and 0 NaN/Inf. Most exponents fall at 126-135, i.e. 0.5 to 1000.
  - **Duplicates.** None exact, none by stat signature.
  - **Low-cardinality files.** 33 files have 4 or fewer distinct Z values. They are natural 2.5D extrusions and hold 1.6% of all values.
  - **Outliers.** One file is offset to about 42,900, four lie between 600 and 2,076, and a few are in inch or metre scale. All are documented as model-unit heterogeneity.
- **Rights.**
  - I opened the README at the pinned commit; it gives per-object licenses only.
  - For five random selected files, I confirmed the license agrees between the two CSVs.
  - CC BY-SA has precedent in 24 accepted manifests.
- **Novelty.**
  - Searching the terms thingi10k, thingiverse and "triangle soup" finds nothing outside this candidate's own staging folder and ledger row.
  - `novelty.py --url` crashed with "Invalid IPv6 URL" because of a malformed URL in another recipe's manifest. This is a tooling bug unrelated to this candidate. I searched the manifests for the Thingi10K host/path by hand instead and found nothing.
  - `--type mesh_geometry` lists modelnet10, polyhaven, smithsonian and freesurfer. The downstream 32-bit corpus has only `modelnet10_mesh_vertices_f32`.
- **Volume.** I probed the HF tree listing (10,000 entries; file sizes only).
  - 718 permissive things have a size-consistent binary candidate with at least 1,000 facets. The 3 MB cap keeps about 566 of them, and 535 remain after the header probes and dedup.
  - A 12 MB cap would add about 100 things for about 3× the output and download, beyond the roughly 100 MB that downstream samples per family. I judged the bound reasonable.
