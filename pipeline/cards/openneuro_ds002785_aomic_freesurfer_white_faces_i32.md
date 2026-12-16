# OpenNeuro ds002785 AOMIC-PIOP1 (CC0) FreeSurfer 6 Cortical White-Matter Surface Meshes: Per-Hemisphere Triangle Vertex-Index Topology (~248k faces, ~124k vertices per hemisphere), Native Big-Endian Int32

- Candidate id: `openneuro_ds002785_aomic_freesurfer_white_faces_i32`
- Width: int32
- Quantity: Triangle face connectivity of the topology-corrected FreeSurfer white-matter surface (?h.white): for each face, three int32 vertex indices into a ~124,000-vertex mesh (17-bit index range). Ordering comes from marching-cubes tessellation plus topology repair, so indices follow a locally coherent, slowly advancing sequence with stride jumps.
- Source: https://openneuro.org/datasets/ds002785
- Resources: https://s3.amazonaws.com/openneuro.org?list-type=2&prefix=ds002785/derivatives/freesurfer/&delimiter=/, https://s3.amazonaws.com/openneuro.org/ds002785/derivatives/freesurfer/sub-0001/surf/lh.white, https://s3.amazonaws.com/openneuro.org/ds002785/dataset_description.json
- License: CC0
- License evidence: https://s3.amazonaws.com/openneuro.org/ds002785/dataset_description.json
- License quote: "Name": "AOMIC-PIOP1", "BIDSVersion": "1.2.0", "License": "CC0" ... "DatasetDOI": "10.18112/openneuro.ds002785.v2.0.0"
- Natural record: One hemisphere surface file (sub-XXXX/surf/lh.white or rh.white). One sample is that hemisphere's complete face array (nfaces x 3 int32 in file order, flattened). Vertex coordinates (float32) are discarded. Only ?h.white is used, because pial, smoothwm, inflated and sphere share the same face topology and would be redundant siblings.
- Estimated samples: 120
- Estimated primary values: 89,500,000
- Estimated download bytes: 540,000,000
- Estimated primary bytes: 358,000,000
- Decode path: Pure stdlib FreeSurfer triangle-surface reader. Check the 3-byte magic 0xFFFFFE, skip the 'created by ...\n\n' comment line, read big-endian int32 nvertices and nfaces, skip nvertices*12 bytes of BE float32 xyz, then read nfaces*3 BE int32. Check 0 <= idx < nvertices, check every vertex is referenced, and check Euler characteristic V - F/2... (V - E + F = 2 with E = 3F/2) for a sphere-topology surface. Byteswap to LE int32 with array('i').byteswap().
- Novelty kind: new_quantity
- Measurement type: mesh_geometry
- Instrument line: freesurfer6_reconall_white_surface
- Archive collection: openneuro
- Novelty evidence: novelty.py --url .../ds002785/derivatives/freesurfer/ --terms ds002785 lh.white triangle: same host only, with no recipe, registry or ledger entry for ds002785. mesh_geometry at 32 bits holds only vertex coordinates (modelnet10_off_mesh_vertices_f32) and normals/UVs (polyhaven_gltf_mesh_normal_texcoord_f32). The only index-topology family is smithsonian_openaccess_gltf_indices_u16 at 16 bits. No 32-bit mesh-connectivity family exists, and no neuroimaging-derived mesh topology at any width. The existing AOMIC recipe (openneuro_ds003097_aomic_cortical_thickness_f32) uses a different dataset (ID1000, ds003097) and a different file (?h.thickness per-vertex scalars).
- Homogeneity: One pipeline (FreeSurfer 6 recon-all on one 3T scanner cohort), one surface type (?h.white), one quantity (vertex indices of triangles). Left and right hemispheres are the same generation process. Take ~60 subjects x 2 hemispheres in sorted subject order (the population is 216 subjects; the 1 GB cap would allow ~150, but ~360 MB is plenty).
- Risks: (1) Strict v2 could pair these slowly increasing local-jump integer sequences with mouselight_*_parent_i32 (SWC parent indices) or snap_roadnet_edges_i32. Differentiators: the 3-periodic triangle structure, the marching-cubes stride jumps, and the 17-bit range. (2) Mesh connectivity is index topology, not a physical measurement. It is ordering-meaningful (indices into a vertex array; the corpus accepts CSR/graph/mesh offsets per the user priorities), but a judge may treat it as an ID stream. (3) The download includes vertex coordinates (~1/3 of bytes), which are discarded. (4) Use one surface type only, to avoid duplicate topology across ?h.pial, ?h.orig and so on.
- Probe evidence: 2026-12-16: S3 delimiter listing of ds002785/derivatives/freesurfer/ returned 219 prefixes (216 sub-XXXX plus 3 non-subject entries). HEAD on sub-0001/surf/lh.white: 200, 4,476,823 bytes. One-byte range GETs on sub-0001 rh.white, sub-0100 lh.white and sub-0216 lh.white: 206. Header range GET: magic fffffe, 'created by root on Sat Mar 9 12:52:48 2019', nvertices 124,319, nfaces 248,634, so faces start at offset 1,491,884. A 2.4 KB face-block range GET decoded to (0,1,2),(3,2,1),(0,17,1),(18,1,17),(0,2,21),...,(26,25,6): locally coherent indices. dataset_description.json: License CC0.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_015120_554972.jsonl`).
