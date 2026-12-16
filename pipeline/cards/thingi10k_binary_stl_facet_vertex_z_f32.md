# Thingi10K (Zhou & Jacobson; Thingiverse 3D-Printing Models, Permissive-License Subset: CC BY, CC BY-SA, CC0/Public Domain, BSD): Binary STL Triangle-Soup Facet Vertex Z Coordinates (Print/Build Axis, Model Units), Native Float32

- Candidate id: `thingi10k_binary_stl_facet_vertex_z_f32`
- Width: float32
- Quantity: Z coordinate of every facet vertex in the raw binary STL triangle soup: 3 vertices per 50-byte facet record, unindexed, so each mesh vertex repeats in about 6 facets. CAD tessellations put many vertices on exact planes and round dimensions, which gives low-cardinality, repeat-heavy f32 with many zero low mantissa bits, a regime unlike indexed or noisy float meshes. Facet normals are left out (some exporters write zeros).
- Source: https://huggingface.co/datasets/Thingi10K/Thingi10K
- Resources: https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/main/metadata/input_summary.csv, https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/main/metadata/contextual_data.csv, https://huggingface.co/datasets/Thingi10K/Thingi10K/resolve/main/raw_meshes/100026.stl, https://huggingface.co/api/datasets/Thingi10K/Thingi10K/tree/main/raw_meshes
- License: Per-file: CC-BY-4.0/3.0, CC-BY-SA, CC0-1.0 / Public Domain, BSD (only these are selected; NC, ND, GPL/LGPL and unknown are excluded)
- License evidence: https://huggingface.co/datasets/Thingi10K/Thingi10K/blob/main/README.md
- License quote: README '# License: Individual objects may fall under a variety of licenses - "Creative Commons - Attribution - Share Alike" - 3680 files - "Creative Commons - Attribution" - 2945 files ... - "Creative Commons - Public Domain Dedication" - 99 files - "Public Domain" - 88 files ... - "BSD License" - 10 files'. metadata/input_summary.csv carries a per-file License column (e.g. '32770,10367,Creative Commons - Attribution - Share Alike,...').
- Natural record: One Thingiverse model file (raw_meshes/<file_id>.stl): one printable part mesh as a binary STL triangle soup.
- Estimated samples: 600
- Estimated primary values: 24,000,000
- Estimated download bytes: 400,000,000
- Estimated primary bytes: 96,000,000
- Decode path: curl the two metadata CSVs and filter file IDs whose License is CC BY, CC BY-SA, CC0/Public Domain Dedication, Public Domain or BSD (6,822 files from 1,416 things). Make a deterministic selection of at most 1 file per thing, capped at 12 MB and about 400 MB total. curl raw_meshes/<id>.stl, keep only binary STLs (file size == 84 + 50*uint32 at offset 80) and reject ASCII ones. In Python: struct-unpack the 50-byte facets ('<12fH'), take floats 5, 8 and 11 (the vertex z values), reject NaN/Inf, and write the native float32 bytes unchanged. Pure stdlib.
- Novelty kind: new_source
- Measurement type: mesh_geometry
- Instrument line: Thingiverse user-uploaded 3D-printing CAD models (binary STL triangle-soup exports), curated as Thingi10K by Q. Zhou and A. Jacobson (2016)
- Archive collection: huggingface (Thingi10K/Thingi10K)
- Novelty evidence: novelty.py --terms thingi10k/stl/thingiverse returned no matches anywhere, and grep of datasets/, staging/, the ledger and the registry for thingi10k|thingiverse found nothing. The existing mesh_geometry members are modelnet10_off_mesh_vertices_f32 (indexed OFF vertices, interleaved), polyhaven glTF normals/texcoords (pipeline), FreeSurfer faces i32 and Smithsonian glTF indices u16. None is an unindexed STL facet soup from 3D-printing CAD, where the vertex repetition and exact-plane quantization differ.
- Homogeneity: One file format (binary STL, float32 LE), one quantity (facet vertex Z in model units, overwhelmingly mm for 3D printing) and one generation process (CAD/modeler export for FDM printing). It is a single component, not an interleaved xyz. Exporters vary (OpenSCAD, Rhino, SolidWorks, MoI), but they write the same record type.
- Risks: (1) Strict v2 overlap with modelnet10_off_mesh_vertices_f32 or other f32 coordinate families. The soup's repetition and plane quantization should separate them but this is unproven. (2) Units are mostly mm, with occasional inch or m models; this is mixed scale inside one quantity. (3) Thingiverse things include near-duplicate variants, so the 1-file-per-thing cap is advised. (4) About 25% of files are ASCII STL and are skipped. (5) CC BY-SA files carry share-alike, and attribution must be carried per file (author and thing id are in contextual_data.csv).
- Probe evidence: The HF dataset API lists raw_meshes/*.stl as individual LFS files (e.g. 100026.stl 68,170 B), not only the 9.6 GB tarball. input_summary.csv (1.85 MB) and contextual_data.csv were fetched and parsed: 6,822 permissive files across 1,416 things. 84-byte header range GETs on 12 random permissive files found 9 binary (size == 84+50n; headers 'Rhinoceros Binary STL', 'STLB ASM 219', 'MoI Binary STL', 'libthing_export') and 3 ASCII. The README license section was confirmed.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_105059_635934.jsonl`).
