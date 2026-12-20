# swisstopo 3D Terrain Service (ch.swisstopo.terrain.3d v1, publication 20250101): Cesium Quantized-Mesh-1.0 Terrain TIN Tiles over Switzerland at Zoom 14, Decoded Per-Vertex Quantized Height and Horizontal (u) Codes (0-32767 tile lattice), One Tile per Sample, Native UInt16

- Candidate id: `swisstopo_terrain3d_quantized_mesh_vertex_codes_u16`
- Width: uint16
- Quantity: Quantized-mesh vertex attributes: the height code (0-32767 mapped linearly to the tile's min/max height) and the u code (0-32767 across the tile's longitude extent). Values are decoded from the stored zigzag-delta u16 arrays, in the TIN vertex order chosen by the Cesium tiler.
- Source: https://raw.githubusercontent.com/geoadmin/doc-tech/master/visualize-data/terrain-service.md
- Resources: https://3d.geo.admin.ch/ch.swisstopo.terrain.3d/v1/layer.json, https://3d.geo.admin.ch/ch.swisstopo.terrain.3d/v1/20250101/14/17101/12438.terrain?v=1.43646.0, https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices
- License: swisstopo Terms of Use for Free Geodata and Geoservices (OGD): free use, redistribution and commercial use, with mandatory source attribution ('© swisstopo').
- License evidence: https://www.swisstopo.admin.ch/en/terms-of-use-free-geodata-and-geoservices
- License quote: "The free geodata and geoservices of swisstopo may be used, distributed and made accessible." ... the data "may be enriched and processed and also used commercially" ... "A reference to the source is mandatory."
- Natural record: One quantized-mesh tile (z/x/y). The sample is the tile's decoded vertex height codes (primary) and u codes (primary). v codes are a symmetric sibling of u and should be emitted as auxiliary or dropped. About 4,600 vertices per z14 tile, 17k at z12, about 1k at z16.
- Estimated samples: 1,500
- Estimated primary values: 13,800,000
- Estimated download bytes: 140,000,000
- Estimated primary bytes: 27,600,000
- Decode path: curl the .terrain tiles, pinned to publication 20250101 and v=1.43646.0. They are served uncompressed as application/vnd.quantized-mesh; gunzip if the body starts with 1f8b. In Python: an 88-byte header (struct '<3d2f4d3d'), vertexCount u32, then three u16 arrays u, v, height. Each value is zigzag-decoded ((r>>1) ^ -(r&1)) and delta-accumulated. Index and extension blocks follow and are ignored. Tile selection: z14 TMS geodetic (tile width 180/2^14 deg); there are 75k tiles in the Swiss bbox 5.95-10.5E, 45.82-47.81N. Take an evenly spaced lattice of about 1,500 tiles and keep only tiles with vertexCount >= 1,000, so that out-of-country, coarse filler tiles are rejected.
- Novelty kind: new_source
- Measurement type: quantized_mesh_terrain_vertex
- Instrument line: swisstopo Cesium terrain tiler (quantized-mesh-1.0 with octvertexnormals and metadata extensions) over swissALTI3D-based national terrain
- Archive collection: swisstopo 3d.geo.admin.ch ch.swisstopo.terrain.3d
- Novelty evidence: novelty.py --terms quantized-mesh swisstopo terrain.3d matches only swisstopo_swisssurface3d_alps_las_z_i32 (32-bit lidar Z, a different product) and the screened-out swissALTI3D f32 COG. No quantized-mesh or TIN terrain format exists anywhere. mesh_geometry at 16 bits has only smithsonian_openaccess_gltf_indices_u16 (triangle indices). --archive swisstopo returns 0 under the proposed key.
- Homogeneity: One service, one tiler, one zoom level and one publication. Every tile uses the same 0-32767 quantization of its own extent. The height and u series are separate homogeneous scalar streams; v is not emitted as primary because it is a symmetric sibling of u.
- Risks: The highest gate risk of the three. Height codes are close to incompressible inside a tile (zlib 1.01-1.06, order-0 entropy about log2(n)), the regime where earlier 16-bit candidates collided on d_bf/c_top3. The u series carries real sequential structure (delta entropy 6.6-7.3 bits vs value entropy 10-11.8, zlib 1.17-1.30) but is still modest. A judge may call the heights new_content_same_modality (terrain) given the screened-out swissALTI3D DEM. The stored zigzag deltas must not be emitted, because they are a coding layer. The tile service may rate-limit heavy use ('access may be restricted'). The lattice is 15-bit (max 32767), honest for u16 but with the top bit unused.
- Probe evidence: layer.json: 200, format quantized-mesh-1.0, maxzoom 18, tiles '20250101/{z}/{x}/{y}.terrain?v={version}', version 1.43646.0. Tiles fetched: z12/4275/3109 (342,532 B, 17,145 vertices, heights 577-2,099.5 m), z14/17101/12438 (92,007 B, 4,614 vertices), z16/68406/49753 (20,415 B, 1,025 vertices). All decoded cleanly with u, v and height spanning 0-32767. Height zlib 1.06/1.03/1.01. u zlib 1.30/1.17, median |du| 12/100. u delta entropy 6.62/7.26/6.96 bits. The service is documented in geoadmin/doc-tech terrain-service.md (publications 20201203, 20250101).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_041743_210823.jsonl`).
