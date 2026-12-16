# AOMIC-PIOP1 FreeSurfer 6 white-surface triangle face indices (int32)

Triangle connectivity of the FreeSurfer 6.0.1 white-matter surface (`surf/?h.white`)
for 60 evenly spaced participants of AOMIC-PIOP1 (OpenNeuro `ds002785`, CC0).
Each sample is one hemisphere's complete face array, `nfaces x 3` int32 vertex
indices in FreeSurfer file order, flattened row-major and converted from big- to
little-endian. Nothing else changes.

## What the numbers are

FreeSurfer builds the white surface by marching-cubes tessellation of the filled
white-matter volume (`mri_tessellate`). It then corrects the topology to a sphere
(`mris_fix_topology`) and places the grey/white boundary (`mris_make_surfaces`).
The face array lists, for each triangle, the indices of its three vertices in the
vertex array. The values are therefore **index topology** (mesh connectivity), not
a physical measurement. They are ordering-meaningful: an index addresses a vertex
row. Consecutive values advance slowly along the tessellation sweep and jump
locally between slices. Typical meshes have about 120k-170k vertices, so the
indices use 17-18 bits and go beyond the int16/uint16 range in every sample
(`verify.sh` enforces max > 65535).

The source stores these values natively as int32, so the series is
`native_numeric`. The bytes are copied exactly; only the byte order changes.

## Scope

- 216 participant directories (`sub-0001` ... `sub-0216`) plus the `fsaverage` and
  `fsaverage5` templates, which are skipped.
- 60 participants, slots `floor(i*216/60)` over the sorted IDs, both hemispheres:
  120 samples.
- 122,543 to 168,751 vertices per mesh, 735,246 to 1,012,494 values per sample.
- Totals: 100,721,760 int32 values, 402,887,040 bytes of primary output.
- Download: 120 surfaces (604,499,910 bytes) plus 60 build stamps and the dataset
  description, about 604.5 MB. About one third of each surface file is vertex
  coordinates, which are discarded. Whole files are fetched because the face offset
  depends on `nvertices`.

Only `?h.white` is used. `?h.pial`, `?h.orig`, `?h.smoothwm`, `?h.inflated`,
`?h.sphere` and `?h.white.preaparc` share the same triangle list and would be
byte-identical copies. Every selected subject carries the same FreeSurfer build stamp
(`stable-pub-v6.0.1-f53a55a`).

## Files

- `discover.sh` / `scripts/discover_selection.py` reproduce `selection.tsv` from
  metadata only: S3 ListObjectsV2 plus 128-byte header range GETs.
- `selection.tsv` pins key, size, MD5 (single-part ETag), `nvertices` and `nfaces`
  for every object (sha256 `d22717338fb9e951a4b068ba880f990bc155972b00395041ff60b3eb841889fe`).
- `download.sh` checks the CC0 license in `dataset_description.json`, then fetches
  and MD5-checks each pinned object with resumable curl. It finishes by running
  `fs_surface.py check-downloads`.
- `build.sh` runs a synthetic self-test, then `fs_surface.py build` (decoder:
  `array('i')` plus byteswap).
- `verify.sh` runs `fs_surface.py verify`. It uses an independent `struct` decoder
  and an independent header parse, and requires byte-exact equality with the
  samples.

Structural checks run in download, build and verify:

- magic `FF FF FE` and a `created by` comment line
- pinned `nvertices` and `nfaces`
- `nfaces == 2*nvertices - 4` (Euler characteristic 2)
- file size at least the end of the faces. A trailing FreeSurfer tag block of about
  1.3 KB is allowed and ignored (at most 1 MiB).
- indices in `[0, nvertices)` and no degenerate faces
- every vertex referenced
- every directed edge unique, with its reverse present (closed, consistently
  oriented 2-manifold), with a small tolerance: at most 32 duplicated and at
  most 32 unpaired directed edges per sample, counted and recorded in the index
  as `dup_directed_edges` / `unpaired_directed_edges`. The first download run
  found exactly one surface with a local defect: `sub-0091` `rh.white` has 6
  duplicated and 6 unpaired directed edges out of 900,750 (no duplicate faces,
  no unreferenced vertices, Euler count exact). This is genuine FreeSurfer
  v6.0.1 output and is kept unmodified rather than dropped or repaired; the
  other 119 surfaces are strictly closed, consistently oriented manifolds.
- pairwise-distinct sample hashes (no duplicate topologies)

## License

`ds002785/dataset_description.json`: `"Name": "AOMIC-PIOP1"`, `"License": "CC0"`,
`"DatasetDOI": "10.18112/openneuro.ds002785.v2.0.0"`. The dataset `CHANGES` file lists
2.0.0 (2020-07-21) as "Upload derivatives". Cite Snoek et al. (2021), Scientific Data 8, 85.

## Caveats

- This is connectivity, not a measurement. Strict v2 may find it close to other
  slowly-advancing index streams such as SWC parent indices
  (`janelia_mouselight_neuron_trees_32bit`) or graph edge lists
  (`snap_roadnet_edges_i32`). The differences are the 3-periodic triangle structure,
  the marching-cubes stride jumps and the 17-18 bit range.
- Left and right hemispheres share one series. They come from the same generation
  process and are samples, not sibling series.
- Human-subject derivative, flagged sensitive per repository precedent. The output
  contains no coordinates, images or demographics.
