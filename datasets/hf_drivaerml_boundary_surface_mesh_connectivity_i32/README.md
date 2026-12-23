# DrivAerML boundary surface mesh polygon connectivity (int32)

The native `Polys/connectivity` Int32 arrays of the car-surface boundary mesh
(`run_<i>/boundary_<i>.vtp`) of 6 DrivAerML simulation runs. Each array is
emitted unchanged as one little-endian int32 sample per run.

- Source: [neashton/drivaerml](https://huggingface.co/datasets/neashton/drivaerml)
  on the Hugging Face Hub, pinned at revision
  `5d448b209bf654503c64ce7261c34fa125f46392`.
- Material: 500 parametrically morphed variants of the DrivAer notchback
  generic road car. Each variant was meshed by one consistent automated
  industrial workflow (BETA-CAE ANSA) and simulated with scale-resolving CFD
  in OpenFOAM v2212 (UpstreamCFD modifications). 484 runs are public.
- Sample = one run's whole boundary connectivity array: the corner point
  indices of every boundary polygon, concatenated in stored order. Runs 1,
  100, 200, 300, 400 and 500 are used: 6 samples, 205,138,103 values,
  820,552,412 bytes. Each sample holds 32.8M-35.6M ids and is 131-143 MB.
- More runs would exceed the 1 GB primary cap, because each natural record is
  ~140 MB. Records are not sharded.

## License and attribution (CC BY-SA 4.0)

DrivAerML is released under the **Creative Commons Attribution-ShareAlike 4.0
International** license. Evidence at the pinned revision:

- the README front matter says `license: cc-by-sa-4.0`;
- its License section says "This dataset is provided under the CC BY SA 4.0
  license";
- the HF API returns `cardData.license = cc-by-sa-4.0` and `gated = false`;
- `LICENSE.txt` is the CC BY-SA 4.0 legal code (sha256 `28a9529c…fd1cf5`).

`download.sh` re-checks all four.

**Attribution:** DrivAerML by N. Ashton, C. Mockett, M. Fuchs, L. Fliessbach,
H. Hetmann, T. Knacke, N. Schonwald, V. Skaperdas, G. Fotiadis, A. Walle,
B. Hupertz and D. Maddix (caemldatasets.org). Cite:

> Ashton, N. et al. *DrivAerML: High-Fidelity Computational Fluid Dynamics
> Dataset for Road-Car External Aerodynamics.* arXiv:2408.11969 (2024).

**ShareAlike:** the emitted samples are an adaptation of the published arrays
(base64-decoded, values byte-identical). Anyone who shares them or a
derivative must do so under CC BY-SA 4.0 with this attribution.

## Format and conversion

Each `boundary_<i>.vtp` is VTK XML PolyData with `byte_order='LittleEndian'`,
`header_type='UInt64'` and no compressor. Every DataArray is one line of
inline base64 that encodes an 8-byte UInt64 header followed by the raw array.
The Piece order is:

1. Points (Float32 x3)
2. Polys/connectivity (Int32)
3. Polys/offsets (Int32, cumulative polygon end)
4. CellData: CpMeanTrim, pMeanTrim, pPrime2MeanTrim, wallShearStressMeanTrim (x3)

**Writer quirk.** In all 6 runs the connectivity UInt64 header is
**16 x the id count** (for run_1, 565,457,648 for 35,341,103 ids). The Points,
offsets and CellData headers are exact. The recipe therefore never takes the
connectivity length from its header:

- `discover.sh` computes the connectivity start from the Points length,
  `ceil((8 + 12*NumberOfPoints)/3)*4`, and confirms the exact tag
  `<DataArray type='Int32' Name='connectivity' format='binary'>`.
- It finds the end by walking backwards from the file tail over the fixed
  CellData blocks and the offsets block (each length is known from
  NumberOfPolys, and each tag and header is checked). The connectivity block
  ends at `</DataArray>`, right before the offsets tag.
- It decodes `offsets[-1]` (the id count) from the last 16 base64 characters
  of offsets and requires the connectivity span to be
  `ceil((8 + 4*count)/3)*4` characters.

All per-run values are pinned in `selection.tsv`: file size, LFS sha256, xet
hash, NumberOfPoints, NumberOfPolys, id count, header value and base64 byte
spans. Discovery costs ~5 KB of range requests per run.

`download.sh` fetches two ranges per run: bytes 0-2047 and one window from 256
bytes before the connectivity base64 to 128 bytes after the offsets base64.
That is ~220-235 MB per run, 1,367,393,328 bytes in total, about 36% of the
full files. The window is resumable: each retry re-requests the missing tail,
and every response segment must be a 206 with the exact Content-Range, the
pinned xet ETag and the pinned LFS X-Linked-Etag. The offsets block is used
only for validation.

`build.sh` base64-decodes the pinned spans, checks the structure and writes
the connectivity payload (after the 8-byte header) unchanged.

Structural checks run in download, build and verify:

- `offsets[-1] == id count` and `len(offsets) == NumberOfPolys`;
- offsets strictly increase, by at least 3 per polygon;
- `min id == 0` and `max id < NumberOfPoints`;
- at most 0.01% of polygons repeat a vertex;
- at least 99% of points are referenced;
- every sample has a distinct sha256.

`verify.sh` re-derives every sample with an offset-free tag-search decoder,
byte-compares it, recomputes the index rows and the realized scope, and
requires max id > 65535.

Polygons are **mixed, not only quads and triangles**. Counted from `offsets`
over all 6 runs (51,245,287 polygons), there are 48,591,727 quads (94.8%),
1,356,346 triangles (2.6%), 1,083,094 pentagons (2.1%), 212,154 hexagons
(0.4%), 1,965 heptagons and one octagon (run_300). No polygon has a repeated
vertex, and every point is referenced in every run. The mean is 4.002-4.004
corners per polygon over the 6 runs.
The exact per-run polygon-size histogram, counted from `offsets`, is written
to each index row and to `filtered/<id>/ingest_stats.json`.

## Novelty and caveats

- New source and instrument line: no recipe uses `neashton/drivaerml`.
  `ahmedml_cfd_surface_mean_pressure_f32` comes from a different HF repo and
  takes pMean floats only.
- Nearest families by modality (`mesh_geometry` index streams):
  - `openneuro_ds002785_aomic_freesurfer_white_faces_i32`: marching-cubes
    cortical triangle meshes;
  - `smithsonian_oa3d_meshsmith_gltf_triangle_index_u32`: photogrammetry
    glTF triangle index buffers.
- This stream is a mixed-polygon CFD wall mesh. A corner count that varies
  per polygon and patch-ordered industrial meshing should differ from both,
  but Strict v2 decides on the bytes.
- Only 6 samples: the 1 GB cap holds at most ~7 records of this size, and
  6 keeps headroom. The runs come from one meshing workflow across morphed
  geometries, so the family is homogeneous.
- Topology indices are point addresses. They carry ordering and magnitude
  meaning, as in the accepted triangle-index families, but they are not
  physical measurements.

## Files

- `discover.sh`: regenerates `selection.tsv` with small probes
  (`WORK_DIR` overrides its scratch directory).
- `download.sh`, `build.sh`, `verify.sh`: protocol scripts. They honour
  `DATA_DIR` and write logs under `$DATA_DIR/logs/<id>/`.
- `scripts/drivaerml_conn.py`: pure-stdlib helper and synthetic self-test.
