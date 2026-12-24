# COMET LiCSAR Sentinel-1 Frame Interferograms: Geocoded Interferometric Coherence (geo.cc.tif, Native UInt8 0-255 Scaled Coherence Magnitude, 0 = outside frame or no data), Deflate+Predictor-2 GeoTIFF, Row-Major as Stored, One Complete Short-Baseline (6/12-day) Interferogram's Coherence Map per Frame, About 50 Frames Evenly Spread over the 176 Relative-Orbit Tracks of LiCSAR_products.public, UInt8

- Candidate id: `comet_licsar_s1_interferogram_coherence_u8`
- Width: uint8
- Quantity: Per-pixel interferometric coherence (normalised complex correlation magnitude of a Sentinel-1 IW pair, scaled to 0-255) on the LiCSAR 0.001-degree geocoded frame grid
- Source: https://comet.nerc.ac.uk/comet-lics-portal/
- Resources: https://gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public/, https://gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public/1/001A_05031_131313/interferograms/20230608_20230620/20230608_20230620.geo.cc.tif, https://gws-access.jasmin.ac.uk/public/nceo_geohazards/LiCSAR_products.public/50/
- License: Copernicus Sentinel data legal notice (free, full and open; reproduction, distribution and adaptation allowed) and CEDA record under Open Government Licence v3
- License evidence: https://catalogue.ceda.ac.uk/uuid/52cda2e0e6c04272ae15ac836c1e8493
- License quote: CEDA 'LiCSAR interferometry products': 'Public data: access to these data is available to both registered and non-registered users. Use of these data is covered by the following licence(s): http://www.nationalarchives.gov.uk/doc/open-government-licence/version/3/'. COMET-LiCS portal: Sentinel-1 results are 'Derived Works of Copernicus data'; EU legal notice: 'EU law grants free access to Copernicus Sentinel Data and Service Information for ... (a) reproduction; (b) distribution; ... (d) adaptation, modification'. The rights evidence is identical to the accepted comet_licsar_s1_unwrapped_phase_f32.
- Natural record: One complete geo.cc.tif coherence raster of one interferogram (for example 3498 x 2689 = 9,406,122 uint8 values)
- Estimated samples: 50
- Estimated primary values: 470,000,000
- Estimated download bytes: 240,000,000
- Estimated primary bytes: 470,000,000
- Decode path: curl the geo.cc.tif files, which are about 4.7 MB each. Read them with a stdlib TIFF reader: classic TIFF, BitsPerSample 8, single band, strips of 2 rows (tag 278 = 2), Compression 8 (zlib.decompress per strip), Predictor 2 (per-row horizontal byte cumsum mod 256). I verified this decoder on the probe file and it gives values 0-251. Discover frames and pairs by parsing the Apache directory listings (track/ -> frame/ -> interferograms/ -> YYYYMMDD_YYYYMMDD/). Pin size, Last-Modified and SHA-256.
- Novelty kind: new_content_same_modality
- Measurement type: insar_coherence
- Instrument line: Sentinel-1 C-SAR IW TOPS (COMET LiCSAR processor)
- Archive collection: COMET LiCSAR public products (JASMIN gws-access nceo_geohazards)
- Novelty evidence: The insar_coherence vocabulary holds only earthbigdata_s1_global_coherence_vv_coh12_u8 (seasonal median 12-day coherence tiles, a different producer and aggregation). LiCSAR is in the corpus only as the f32 unwrapped phase (geo.unw.tif, a different file and quantity); no recipe, registry row or ledger row references geo.cc.tif. My strict_v2 feature pre-screen of the decoded probe against the 802 8-bit library entries gave nearest fdist 0.230 (landsat5 MSS DN), then 0.264 (tr_ood landsat MSS) and 0.325 (GLORIA). earthbigdata coherence is not among the 8 nearest, so the per-pair speckle-limited coherence differs statistically from the seasonal median.
- Homogeneity: One processor (LiCSAR/GAMMA), one scaling (0-255), one grid spacing (0.001 deg), one product type. Restrict pairs to 6- or 12-day temporal baselines (one per frame, for example the most recent short pair in the public folder) so temporal decorrelation is comparable. Skip the bovldiff/sbovldiff burst-overlap .cc files and mag_cc.
- Risks: Same product line as an accepted f32 recipe (a different file and quantity, but a judge may weigh 'same source'). Choose frames other than 001A_05031_131313 and the other 24 pairs pinned in comet_licsar_s1_unwrapped_phase_f32/sources.tsv. About 31% zeros outside the frame footprint. d_bf/c_top3 not measured. The JASMIN public GWS has no checksum manifest, so pin by size and SHA-256.
- Probe evidence: A one-byte range GET with -L on 20230608_20230620.geo.cc.tif returned 206 (content-length 4,662,432, last-modified 2025-11-25). TIFF tags: 3498x2689, BitsPerSample 8, Compression 8, Predictor 2, RowsPerStrip 2, 1345 strips, WGS84 0.001 deg. Decoded: 252 distinct values, H0 5.81, delta-H 3.42, zero share 0.314, xz 2.03x, zlib 1.68x. The listing shows 176 track dirs; track 50 has 20 frames, and frame 050A_02141_111212 has 22 interferograms.

Proposed by the autocollect scout on 2026-12-24 (transcript `.data/pipeline/logs/scout_8bit/scout.20261224_013434_320186.jsonl`).
