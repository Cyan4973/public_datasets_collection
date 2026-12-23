# DrivAerML boundary surface-mesh polygon connectivity int32 development

## Outcome

Accepted `hf_drivaerml_boundary_surface_mesh_connectivity_i32`. It contains the native int32 `Polys/connectivity` arrays of the car-surface boundary mesh of 6 DrivAerML road-car CFD runs, one sample per run.

- Each sample is the complete face-to-vertex topology of the automated industrial CFD wall mesh of one morphed DrivAer notchback variant.
- The topology is mixed-polygon and quad-dominant, stored in patch order.
- It is a new source and instrument line within the existing `mesh_geometry` modality, which already holds FreeSurfer triangle faces i32 and Smithsonian glTF triangle indices u32.
- Strict v2 measures it as novel (OK).

## Source and rights

- Source: Hugging Face `neashton/drivaerml`, pinned at revision `5d448b209bf654503c64ce7261c34fa125f46392`.
- Data: 500 parametrically morphed DrivAer notchback variants (484 public). Each was meshed by one consistent BETA-CAE ANSA workflow and simulated in OpenFOAM v2212 with UpstreamCFD modifications.
- License: CC BY-SA 4.0. The evidence, all re-checked by `download.sh`:
  - the README front matter says `license: cc-by-sa-4.0`;
  - the README License section says "This dataset is provided under the CC BY SA 4.0 license";
  - the HF API reports `cardData.license = cc-by-sa-4.0` and `gated = false`;
  - `LICENSE.txt` (sha256 `28a9529c…fd1cf5`) is the CC BY-SA 4.0 legal code.
- Attribution: Ashton et al., *DrivAerML*, arXiv:2408.11969 (2024). The manifest and README carry it with the ShareAlike notice, the same shape as the accepted `ahmedml_cfd_surface_mean_pressure_f32`.
- Per-file pins in `selection.tsv`: VTP size, LFS sha256, xet hash, NumberOfPoints, NumberOfPolys, id count, connectivity header value, and the base64 spans.
- Every range response must be a 206 with the exact Content-Range, a CDN ETag equal to the xet hash, and an X-Linked-Etag equal to the LFS sha256.

## Shape and conversion

- Natural record: one run's `run_<i>/boundary_<i>.vtp`, specifically its `Piece/Polys/DataArray Name='connectivity'`. The file is VTK XML PolyData: LittleEndian, header_type UInt64, uncompressed inline base64.
- Fetch: two ranges per run, the 2,048-byte XML head and one window covering the connectivity and offsets base64 blocks. That is 1,367,393,328 bytes in total, 35.7% of the 3.83 GB of full files. The offsets block is used only for validation.
- Conversion: base64 decode, strip the 8-byte UInt64 header, and write the 4·count payload bytes unchanged as LE int32. There is no reindexing, reordering or triangulation.
- Writer quirk: the connectivity UInt64 header is 16 × the id count in all runs. It is pinned but never used as a length. The length comes from the closing `</DataArray>` before the offsets tag, and is cross-checked against `offsets[-1]` and `len(offsets) == NumberOfPolys`.
- Validation in download, build and verify:
  - offsets strictly increase by at least 3;
  - min id is 0 and max id is below NumberOfPoints;
  - at most 0.01% of polygons repeat a vertex (observed: 0);
  - at least 99% of points are referenced (observed: 100%);
  - sample sha256 values are pairwise distinct.
- Excluded: Points, offsets, the CellData flow fields, volume meshes, STL/STEP and images. The recipe has no auxiliary series.

## Accepted output

- Runs: 1, 100, 200, 300, 400, 500
- Primary samples: 6
- Primary values: 205,138,103
- Primary bytes: 820,552,412
- Values per sample: 32,767,315 (run 300) to 35,629,021 (run 500); median 34,183,948
- NumberOfPoints: 8,201,306–8,920,144; max id = NumberOfPoints − 1 in every run
- Polygons: 51,245,287
  - quads: 48,591,727 (94.8%)
  - triangles: 1,356,346 (2.6%)
  - pentagons: 1,083,094 (2.1%)
  - hexagons: 212,154 (0.4%)
  - heptagons: 1,965
  - octagons: 1 (run 300)
- Ids per polygon: 4.0018–4.0042 per run
- Aggregate SHA-256 of the samples in index order: `7773a9793339e2c7c6e9d81bf9458bde7c5fa370d8b8edd5e7834fd07cb90061`
- Strict v2: OK. best_bf is 4.5625 (top op `zl.range_pack`) and gap is −1.15%.
  - The nearest family is local `fiskeridir_landing_notes_product_weight_10g_u32`: fdist 0.3691, d_bf 0.4583, c_top3 0.6132. It is not a clone.
  - There are no redundant series, no sibling clones and no fill warnings.
  - The single lag-4 interleave warning (ratio 0.35) is a verified false positive (see below).

## Judge checks

- **Gate:** `gate.py` passes with no warnings.
- **Verify:** I ran `verify.sh` myself and got `verify ok samples=6 values=205138103 bytes=820552412 distinct_payloads=6`. The offset-free tag-search decoder and the offset-based decoder agree, and both match the stored bytes exactly. `build.sh` and `verify.sh` contain no network calls.
- **Bytes:** I decoded runs 001, 300 and 500 with stdlib `array`.
  - Each run starts at 0, and the first polygons are quads such as 0,1,2,3 / 4,5,6,7 / 6,8,9,10.
  - Byte 3 is always 0 and byte 2 takes 126–137 values: 24-bit point addresses in a native Int32 array. The width is honest; every mesh has more than 8M points.
  - The |Δ| bit-length distribution is broad, with modes at 1 and 5–7 bits, tails up to 22 bits, and 3% zero deltas.
  - The new-max fraction is 0.250, about one new vertex per polygon.
- **Near-duplicates:** none. I hashed content-defined chunks of the delta stream, which are invariant to renumbering by a constant offset. Over the first 8M ids of run_001, only 0.32–0.36% of chunks also appear in runs 100, 300 or 500. Each run is a regenerated mesh, not a morph of one topology.
- **Live source:** a range GET of run_1 at byte 141,537,425 returned 206 with ETag equal to the pinned xet hash and X-Linked-Etag equal to the pinned LFS sha256. It decodes to header 565,457,648 (the 16× quirk) and to 22 ids identical to the stored sample.
- **Rights:** I read the pinned README.md, LICENSE.txt (sha256 matches) and api_info.json. CC BY-SA 4.0 covers the dataset repository, including the boundary VTPs. The scripts contain no credentials, and the data has no personal content.
- **Novelty:**
  - `novelty.py` (run through a scratch wrapper, because the tool crashes on an unrelated malformed corpus URL) finds no other recipe on `neashton/drivaerml`. The only sibling is AhmedML pMean, a different repo and quantity.
  - `--type mesh_geometry` returns 8 families, including FreeSurfer faces i32 and Smithsonian triangle indices u32.
  - `--instrument CFD` returns 0.
  - The label is therefore `new_source`, not a new modality.
- **Interleave warning:** this is polygon-corner structure, not multi-component interleave. Over 8,358,190 quads of run_001, the per-corner mean/N is 0.5007 at all four corners and the per-edge mean |Δ| is 2080–2312. The corners are exchangeable references to one point array, and polygon sizes are mixed, so de-interleaving would be an arbitrary remap. This follows the accepted FreeSurfer lag-6 and Smithsonian lag-3 precedents.
- **Volume:** only 6 samples, although the source offers 484 runs. Each natural record is 131–143 MB, so the 1 GB cap admits about 7, and records are not sharded. Precedents with ≤8 cap-bound samples include `hydrosheds_v1_flow_accumulation_30s_u32` (6), `sentinel2_l2a_reflectance_cogs_u16` (6) and `suitesparse_tsopf_power_network_kkt_values_f64` (7). The 820 MB kept is well above the roughly 100 MB that downstream selection uses.
