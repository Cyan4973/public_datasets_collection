# Capella Space Open Data (CC BY 4.0, AWS) X-band Stripmap VV Single-Look Complex (SLC) GeoTIFFs: Native CInt16 Complex Pixels, Real (In-Phase) Component De-interleaved as Int16, One Complete SLC Image per Sample

- Candidate id: `capella_sm_vv_slc_cint16_real_component_i16`
- Width: int16
- Quantity: Real (in-phase) part of the focused single-look complex SAR pixel (native signed 16-bit integer, Capella SLC CInt16), row-major over the whole image
- Source: https://registry.opendata.aws/capella_opendata/
- Resources: https://capella-open-data.s3.amazonaws.com/?list-type=2&prefix=data/, https://capella-open-data.s3.amazonaws.com/data/2024/9/24/CAPELLA_C13_SM_SLC_VV_20240924045643_20240924045645/CAPELLA_C13_SM_SLC_VV_20240924045643_20240924045645.tif, https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/capella_opendata.yaml, https://capella-open-data.s3.us-west-2.amazonaws.com/stac/catalog.json
- License: CC BY 4.0
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/capella_opendata.yaml
- License quote: License: | [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/) (Capella Space Synthetic Aperture Radar (SAR) Open Dataset; Resources: arn:aws:s3:::capella-open-data/data/, RequesterPays: False)
- Natural record: One complete Capella SLC GeoTIFF (one SAR collect), with the real plane of its CInt16 pixel array emitted row-major (Q is a statistically symmetric sibling and is not emitted). Restricted to one mode and polarisation, Stripmap (SM) VV, which has 118 SLC files in the bucket (2022-2024, satellites C09-C15).
- Estimated samples: 15
- Estimated primary values: 375,000,000
- Estimated download bytes: 1,000,000,000
- Estimated primary bytes: 750,000,000
- Decode path: Pure stdlib. Classic little-endian TIFF (magic 42) with the IFD at the end of the file. Probed tags: 256/257 width/height (1871x5026 in the probe file), 258 BitsPerSample=32, 339 SampleFormat=5 (complex integer, i.e. GDAL CInt16), 259 Compression=8 (Deflate, no predictor), 322/323 tiles of 512x512, 324/325 TileOffsets/TileByteCounts. For each tile: zlib.decompress, then struct-unpack '<h' pairs (I,Q), keep I, crop the edge-tile padding, and assemble rows. Pixel order and values are native; no scaling is applied. The ImageDescription tag (270) carries the Capella JSON metadata, which can be kept as an auxiliary.
- Novelty kind: new_source
- Measurement type: sar_complex_slc
- Instrument line: capella_xband_sar_stripmap
- Archive collection: aws_open_data_capella
- Novelty evidence: novelty.py (patched local copy; the repo copy crashes on a malformed recipe URL) --url capella-open-data/data/ --terms Capella SLC. The only same-host recipe is capella_cphd_pvp_arp_state_vectors_f64 (64-bit per-pulse platform state vectors range-fetched from CPHD files: different product files and a different quantity). The only sar_complex_slc family is umbra_spotlight_sicd_complex_slc_f32 (32-bit float SICD, a different vendor). There is no 16-bit SLC anywhere. The registry has sentinel1_wave_slc_cint16 as blocked ('no unauthenticated binary access'), so native CInt16 SLC was already wanted. --type sar_complex_slc --archive capella-open-data: 0 same-archive hits.
- Homogeneity: Single vendor and processor, one imaging mode (Stripmap) and one polarisation (VV). Each sample is one whole collect, with only the real component, so there is one homogeneous scalar stream per series. HH and the SP/SS modes are excluded to avoid mixing resolution and geometry regimes.
- Risks: (1) Strict v2: in the probe tile, SLC I values are near-Laplacian speckle with std ~58, range -534..511, entropy 7.7 bits and zlib 1.62. That could sit close to the existing noise-like ci16 I/Q families (zenodo_crab_giant_pulse_sigmf_ci16, zenodo_v16_nb_iot_sigmf_ci16) or to low-amplitude i16 waveforms. Bright urban scenes widen the tails, but the gate outcome is uncertain. (2) Width honesty: most values fit in about 10 bits, though the high byte is genuinely used (sign and |v|>255). (3) Volume: whole files must stay under the 1 GB cap. The 15 smallest SM VV files (25-130 MB compressed, ~1.0 GB download) give ~750 MB of I-plane, so the sample count is modest (15-19). (4) Per-image calibration scale factors differ (kept in metadata; native integers are emitted). (5) The files are large tiled GeoTIFFs; the IFD sits at the end of the file, so the parser must read the tail.
- Probe evidence: 2026-12-20: S3 ListObjectsV2 (anonymous) returned 12,243 keys, including 956 SLC .tif files (SM VV 118, SM HH 91, SP HH 521, SS HH 196, ...). A one-byte range GET on CAPELLA_C13_SM_SLC_VV_20240924045643 returned HTTP 206. Header read: magic 42, IFD offset 25,163,882; tags BitsPerSample 32, SampleFormat 5, Compression 8, tiles 512x512, 1871x5026. One tile was decoded (648,824 bytes zlib to 1,048,576): I and Q each 262,144 values, I min -534 max 511, std 58.5, order-0 entropy 7.71 bits, zlib-6 ratio 1.62, 1.1% zeros (Q matches).

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_121416_860181.jsonl`).
