# OpenTopography CA21 Salt Creek and Ferrum SfM per-point surface normal int8 development

## Outcome

Accepted `opentopography_ca21_saltferrum_sfm_point_normal_i8`. The recipe emits the native signed 8-bit per-point surface-normal components that Agisoft Metashape writes into the LAS `normals` extra bytes of two sibling OpenTopography southern San Andreas Fault (sSAF) small-UAS structure-from-motion dense point clouds.

This is the first per-point surface-normal family in the corpus at any width. The existing OpenTopography LAZ recipes carry point coordinates: Bunds, Eaton and the LPS satellite stereo recipe emit X as int32. The existing normal families are of a different kind: glTF mesh vertex normals (f32), PBR normal-map textures (u16) and rendered G-buffer normals (f16). The Poly Haven 8-bit `nor_gl` X texture attempt was rejected as a clone.

## Source and rights

| campaign | DOI | OT collection | tiles | listing bytes |
|---|---|---|---|---|
| CA21_Salt (Salt Creek) | 10.5069/G9TX3CK0 | OT.072022.32611.1 | 58 | 19,080,880,274 |
| CA21_Ferrum (Ferrum) | 10.5069/G93F4MT2 | OT.062022.32611.1 | 98 | 21,782,644,381 |

- Source: the anonymous public MinIO bucket `https://opentopography.s3.sdsc.edu/pc-bulk/`, prefixes `CA21_Salt/` and `CA21_Ferrum/`. Every `.laz` key's size is pinned from the listing and confirmed with HEAD. The bucket ETags are placeholders, so `sources.tsv` pins header-block and chunk-table SHA-256s instead.
- License: CC0 1.0. Both DataCite records carry `rightsIdentifier = cc0-1.0` (SPDX). The OpenTopography portal metadata pages for both collections show the CC0 1.0 dedication and link the exact `pc-bulk/CA21_Salt/` and `pc-bulk/CA21_Ferrum/` paths. `download.sh` re-checks that the rightsList is exactly `['cc0-1.0']` and that the titles are as expected.
- Safety: bare desert terrain near the Salton Sea; no personal data.

## Shape and conversion

- Layout, identical on all 156 tiles and enforced at discovery, download, build and verify:
  - LAS 1.2 from Agisoft Metashape;
  - PDRF 2 with 29-byte records (20 POINT10 + 6 RGB12 + 3 extra bytes);
  - LASzip compressor 2 with 50,000-point chunks;
  - exactly one extra-bytes descriptor: data_type 22 (char[3]), name `normals`, scale 1/127.
- Natural record: one LAZ tile. The sample is its chunk-aligned leading prefix, 10 LASzip chunks or 500,000 points in stored Metashape order, or the whole tile when it is smaller. This is the same pattern as the accepted Eaton and LPS LAZ recipes. `download.sh` range-fetches only each prefix plus the chunk table: 798,023,471 + 168,360 bytes instead of 40.9 GB.
- Decode: `tools/laz/laszip.py` `decode_pointwise_chunk`. Each chunk must consume exactly its chunk-table byte length, and decoded XYZ must fall inside the header bounds.
- Emission: record byte 28 (normal z) and byte 26 (normal x) are copied unchanged as int8. Normal y (byte 27) has the same statistical regime as x and is not emitted. XYZ, RGB, intensity and classification (all 0) are not emitted.
- Field identity: on every tile the triple is a quantized unit vector. Per-tile median norm is 126.206-126.396 codes, 100% of points fall in [124, 127.5], and the maximum norm is 126.988.

## Accepted output

| series | samples | values (= bytes) | per-tile H0 (bits) | aggregate SHA-256 (sorted concat) |
|---|---|---|---|---|
| `ca21_sfm_normal_z_i8` | 156 | 74,816,909 | 1.27-7.34 | `213b61556ace254209d90ade7bf9b672c2bbae4f734cc93fa5511f45f44731af` |
| `ca21_sfm_normal_x_i8` | 156 | 74,816,909 | 5.00-7.98 | `af4def2c89d2c01e86a30289c1cd3376a22ebd239af351f268f498fe73ff0bc3` |

- Primary total: 149,633,818 bytes in 312 samples.
- Per campaign and series: CA21_Salt 27,636,657 values, CA21_Ferrum 47,180,252 values.
- Sample size: 147 tiles × 500,000 values; 9 whole tiles of 24,249-371,570 values; median 500,000.
- z: range −111..126, aggregate mode share 0.575, per-tile mode share at most 0.763.
- x: range −126..126, per-tile mode share at most 0.098.
- Strict v2 verdict OK, with no redundant series, sibling clones, fill warnings or interleave warnings:
  - z: best_bf 2.10, gap −4.21 %, nearest alphaearth embedding i8 (fdist 0.232, d_bf 0.42, c_top3 0.33);
  - x: best_bf 1.21, gap −0.45 %, nearest smollm2-135M q8 MLP weights (fdist 0.149, d_bf 0.152, c_top3 0.155; not a clone).

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by the judge: PASS in 35 s. It byte-compares all 312 samples against a re-derivation from a sparse reconstruction through laszip's header, chunk-table and chunk iterator, with the descriptor parsed independently.
- `build.sh`: reads only local files. No network calls and no credentials in the build or verify scripts.
- Independent decode by the judge: chunk 0 of Salt_Creek_1 0-5, Ferrum 5-5 and Salt_Creek_2 2-5. Bytes 28 and 26 match the stored samples exactly. y has the same regime as x (H0 within about 0.2 bits). x has a consistent small negative mean, which fits terrain sloping toward the Salton Sea.
- Byte statistics on 5 samples, including small whole tiles: z is ceiling-peaked at 126 on flat tiles, and broad but mostly positive on steep Salt badland tiles. Same lattice, so this is a difference in content within one regime. x is a bell over −126..126. No duplicate sample hashes.
- Rights: DataCite JSON for both DOIs, one re-fetched live, plus the OT portal pages for both collection IDs, which tie each DOI to its `pc-bulk` path and to CC0 1.0.
- Novelty:
  - `novelty.py` term, type, instrument, archive and vocabulary checks found no per-point surface normal at any width, locally or downstream.
  - The URL check (run through a /tmp wrapper) found only same-host OT matches; no recipe reads the CA21_Salt or CA21_Ferrum paths.
  - Tool note: `novelty.py --url` crashes on malformed URLs in two unrelated accepted recipes, `exomol_trans_einstein_a_f32` and `nist_linear_axis_testbed_rail_degradation_imu_rate_gyro_f64`.
