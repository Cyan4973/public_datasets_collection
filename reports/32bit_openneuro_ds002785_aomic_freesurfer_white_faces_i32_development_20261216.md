# AOMIC-PIOP1 FreeSurfer white-surface triangle face indices int32 development

## Outcome

Accepted `openneuro_ds002785_aomic_freesurfer_white_faces_i32`. It contains the triangle connectivity of the FreeSurfer 6.0.1 topology-corrected white-matter surface (`surf/?h.white`) for 60 evenly spaced AOMIC-PIOP1 participants on OpenNeuro ds002785, one sample per hemisphere.

This is the corpus's first 32-bit mesh connectivity family. Mesh index topology already exists locally at 16 bits (`smithsonian_openaccess_gltf_indices_u16`, photogrammetry scan meshes), so the novelty is new content in a known modality, not a new modality. The content comes from a different generation process (marching-cubes tessellation of an MRI white-matter volume, then topology correction to a sphere) and has a different index range (17–18 bits per mesh).

The recipe does not overlap `openneuro_ds003097_aomic_cortical_thickness_f32`, which comes from a different AOMIC dataset (ID1000) and emits per-vertex float thickness scalars.

## Source and rights

- Source: public anonymous S3 bucket `s3.amazonaws.com/openneuro.org`, prefix `ds002785/derivatives/freesurfer/`. There are 216 `sub-NNNN` directories plus the `fsaverage` and `fsaverage5` templates, which are skipped. Objects were last modified on 2020-07-20.
- Dataset version: 2.0.0, DOI 10.18112/openneuro.ds002785.v2.0.0.
- License: CC0. `dataset_description.json` (sha256 `45b7ee374f116c67bb5da58d43b574b80faff910ff860541ab04f97ffd181dbd`) declares `"License": "CC0"` and `"Name": "AOMIC-PIOP1"`, and `download.sh` fails if either changes.
- The dataset `CHANGES` file records 2.0.0 (2020-07-21) as "Upload derivatives". No separate license file exists under `derivatives/` or `derivatives/freesurfer/`.
- Citation: Snoek et al. (2021), Scientific Data 8, 85.
- Safety: deidentified human-subject derivative, flagged `contains_sensitive_data = true` per the ds000030 and ds003097 precedents. Only connectivity is emitted: vertex coordinates, the FreeSurfer tag block, participant tables and images are discarded or never downloaded.

## Shape and conversion

Each natural record is one hemisphere's `?h.white` FreeSurfer triangle surface. The recipe:

1. validates the magic `FF FF FE`, the `created by` comment line, and big-endian int32 `nvertices` and `nfaces` against the values pinned in `selection.tsv`;
2. skips the `12·nv` bytes of float32 coordinates;
3. reads `3·nf` big-endian int32 face indices and writes them little-endian in file order, flattened row-major (`nf × 3`).

There is no reindexing, sorting, delta coding or face reordering.

Only `?h.white` is used. The pial, orig, smoothwm, inflated, sphere and white.preaparc surfaces share its face list.

Selection takes the 216 participant IDs sorted, picks slots `floor(i·216/60)`, and requires `recon-all.done`, no `recon-all.error`, and the exact v6.0.1 build stamp. No participant failed eligibility.

Structural checks run in download, build and verify:

- `nf == 2·nv − 4` (Euler characteristic 2)
- indices in range and no degenerate faces
- every vertex referenced
- a closed, consistently oriented manifold, tolerating at most 32 duplicated and 32 unpaired directed edges per sample
- distinct topology hashes
- `max > 65535`

One surface carries a genuine FreeSurfer local orientation defect: `sub-0091` `rh.white` has 6 duplicated and 6 unpaired directed edges out of 900,750. It is kept unmodified and recorded in the index.

## Accepted output

- Series: `aomic_piop1_white_surface_face_vertex_indices_i32` (primary, `native_numeric`, int32 LE)
- Participants: 60 (`sub-0001` … `sub-0213`), both hemispheres
- Primary samples: 120, all with distinct topologies
- Primary values: 100,721,760
- Primary bytes: 402,887,040
- Vertices per mesh: 122,543 to 168,751; values per sample: 735,246 to 1,012,494; median 829,536
- Maximum index overall: 168,750 (18 bits)
- Samples with orientation defects: 1 (`sub-0091` rh)
- Download: 120 surfaces (604,499,910 bytes) plus 60 build stamps and the dataset description, about 604.5 MB; about 67% of the downloaded bytes are kept.
- Strict v2: STRONG
  - best_bf 7.17, top operation `zl.delta_int`, Transformer gap −27.37%
  - nearest family `usgs_3dep_nc_geiger_laz_x_i32` at fdist 0.172, d_bf 1.12, c_top3 1.26 (not a clone)

## Judge checks

- `python3 tools/autocollect/gate.py staging/openneuro_ds002785_aomic_freesurfer_white_faces_i32`: PASS, no warnings.
- `bash staging/.../verify.sh`, run by the judge: `verify ok samples=120 values=100721760 bytes=402887040 median_values=829536.0 distinct_topologies=120`.
  - It uses an independent struct decoder and requires byte-exact equality with the samples.
  - It re-checks the MD5 of every source file.
- `build.sh` and `verify.sh` contain no network access; they read only `.data/downloads`. No credentials appear in any script.
- Bytes, read with stdlib `array` on 6 samples spanning the selection:
  - indices span exactly `[0, nv−1]`, and the upper 16 bits take values 0–2;
  - the vertex reference-count histogram peaks at 6;
  - median |Δ| ≈ 20 and 90th percentile ≈ 1,100 (the slice stride);
  - opening faces show marching-cubes quad pairs.
- Advisory interleave lag 6 (ratio 0.49): verified false positive.
  - All three corners have mean/nv ≈ 0.500 and the same range, so they are cyclically exchangeable references to a single quantity.
  - The lag-6 and lag-2 structure comes from quad pairs and shared edges.
  - Flat storage matches the accepted `smithsonian_openaccess_gltf_indices_u16` index buffers.
- Near-duplication: joint LZMA compression of lh+rh and cross-subject pairs saves only 0.2–2.0%.
- Rights:
  - read `dataset_description.json` (CC0) and the upstream `CHANGES` file ("Upload derivatives");
  - S3 listings show no derivative-level license that would override the dataset CC0.
- Novelty:
  - the ds002785 path appears nowhere in the corpus, registry or ledger except this staging recipe;
  - `mesh_geometry` holds only vertex or attribute floats at 32 bits and indices at 16 bits;
  - `graph_topology_ids` at 32 bits (`snap_roadnet_edges_i32`) is not a Strict v2 clone.
