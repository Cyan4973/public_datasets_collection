# Thingi10K Binary STL Facet-Vertex Z (float32)

Vertex Z coordinates of every facet in raw binary STL triangle soups from
Thingi10K (Q. Zhou and A. Jacobson, 2016). Thingi10K is a corpus of 10,000
3D-printing model files featured on Thingiverse between 2009 and 2015. This
recipe keeps only the permissively licensed subset.

## Material

- Source: the Hugging Face dataset repo `Thingi10K/Thingi10K`, pinned at commit
  `2d5d3b2f3cd3711028ad75b12788c13b25559ec6`. The files are individual
  `raw_meshes/<file_id>.stl` LFS objects. The 9.6 GB `Thingi10K.tar.gz` is
  not used.
- Natural record: one Thingiverse model file, i.e. one printable part exported
  as a binary STL.
- Primary series `thingi10k_stl_facet_vertex_z_f32`: for each 50-byte facet
  record `'<12fH'` (normal xyz, v1 xyz, v2 xyz, v3 xyz, uint16 attribute), the
  three vertex Z floats (record float indices 5, 8, 11) in facet order:
  `v1.z, v2.z, v3.z, next facet...`. The 4-byte little-endian IEEE-754
  binary32 words are copied verbatim, so there is no numeric conversion.
- Not emitted: facet normals (some exporters write zeros), vertex X/Y, the
  attribute word, and the 80-byte header. Z is the single representative
  coordinate component. X and Y are the same kind of coordinate (same
  exporters, same units), so emitting them would add sibling clones.
- Units: "model units (predominantly mm)". STL has no unit field and Thingi10K
  records none. Almost all 3D-printing models are in millimetres, but some
  files may be in inches or metres. Values are not rescaled.
- Triangle-soup repetition: STL is unindexed, so each mesh vertex is repeated
  once for every incident facet (about 6 times on closed manifold meshes). CAD
  tessellation also puts many vertices on a few exact planes (bases, tops,
  steps). Expect low cardinality per file, strong exact repetition, and many
  trailing zero mantissa bits. This differs from indexed vertex arrays such as
  `modelnet10_off_mesh_vertices_f32`, which store each vertex once and
  interleave x/y/z.

## Selection (deterministic, see `scripts/discover.py`)

1. License: `License` must be one of `Creative Commons - Attribution`,
   `Creative Commons - Attribution - Share Alike`,
   `Creative Commons - Public Domain Dedication`, `Public Domain` or
   `BSD License` in both `metadata/input_summary.csv` (per file) and
   `metadata/contextual_data.csv` (per thing). Every NC, ND, GPL/LGPL and
   unknown-license file is excluded.
2. Format: `.stl` files whose LFS size satisfies `size = 84 + 50*n`, with
   1,000 <= n and size <= 3,000,000 bytes (about 60k facets). ASCII STLs are
   skipped.
3. One file per thing, which avoids near-duplicate variants of the same
   design: walk things in ascending id and take the lowest file id that passes
   a range-GET header check (uint32 facet count at offset 80 equals n) and
   whose LFS sha256 has not already been selected.
4. The result is pinned in `sources.tsv`: file id, thing id, license, author,
   size, facet count and sha256.

`download.sh` re-checks size, sha256 and the binary facet count of every file.
`build.sh` excludes a file whose Z values contain any NaN/Inf, or whose Z
values are all identical. It records the reason in
`filtered/<id>/ingest_stats.json`, and no individual values are dropped.
`verify.sh` re-decodes each STL along a separate path (`struct '<12fH'`,
Python floats, `math.isfinite`, re-pack `'<f'`). It checks the sample bytes,
the index fields (including min/max taken from the stored f32), the license
of every sample, duplicate samples, the floors and the manifest counts.

## License and attribution

Each sample carries its own license. The index row of every sample records
`file_id`, `thing_id`, `license`, `author` and the Thingiverse thing URL, so
attribution can be given per file. Files under `Creative Commons -
Attribution - Share Alike` (the majority) are **share-alike**: derivatives
must be distributed under the same license, with attribution to the author.
CC BY files require attribution. Public-domain and CC0 files carry no
conditions. Cite Thingi10K:

> Q. Zhou and A. Jacobson, "Thingi10K: A Dataset of 10,000 3D-Printing
> Models", arXiv:1605.04797, 2016.

## Run

```bash
bash staging/thingi10k_binary_stl_facet_vertex_z_f32/download.sh
bash staging/thingi10k_binary_stl_facet_vertex_z_f32/build.sh
bash staging/thingi10k_binary_stl_facet_vertex_z_f32/verify.sh
```

Re-resolving the selection (network, about 600 small range requests):
`python3 -I scripts/discover.py /tmp/work sources.tsv`.
