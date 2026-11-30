# NASA MEaSUREs ITS_LIVE v2 Static Regional Glacier Surface-Velocity Mosaics (RGI regions, 120 m, velocity magnitude v), Native Float32 COG

- Candidate id: `its_live_v2_glacier_velocity_mosaic_f32`
- Width: float32
- Quantity: Glacier and ice-surface flow speed (m/yr) from feature tracking of Landsat, Sentinel-1 and Sentinel-2 image pairs, composited per RGI region. Stable ground reads about 0.05-0.5 m/yr of noise; glaciers range from tens to thousands of m/yr.
- Source: https://its-live.jpl.nasa.gov/
- Resources: https://its-live-data.s3.amazonaws.com/?list-type=2&prefix=velocity_mosaic/v2/static/cog/, https://its-live-data.s3.amazonaws.com/velocity_mosaic/v2/static/cog/ITS_LIVE_velocity_120m_RGI12A_0000_v02_v.tif, https://its-live-data.s3.amazonaws.com/velocity_mosaic/v2/static/cog/ITS_LIVE_velocity_120m_RGI02A_0000_v02_v.tif, https://its-live-data.s3.amazonaws.com/README.html
- License: NASA MEaSUREs ITS_LIVE open data (NASA Earth science data policy: free and open, no restrictions; citation requested) -- verify README wording
- License evidence: https://its-live-data.s3.amazonaws.com/README.html
- License quote: UNVERIFIED in this scouting pass: the README.html in the public bucket was not read. ITS_LIVE is a NASA MEaSUREs product (zarr attrs: 'project': 'ITS_LIVE, a NASA MEaSUREs project'), distributed openly under NASA's open Earth-science data policy. The builder or judge must quote the README or the NSIDC landing page before acceptance.
- Natural record: One regional static velocity mosaic COG (…_RGI<NN>A_0000_v02_v.tif), with valid cells (non -32767) in row-major order. Proposed regions: 02, 06, 07, 10, 11, 12, 18 (western Canada/US, Iceland, Svalbard, North Asia, Central Europe, Caucasus, New Zealand).
- Estimated samples: 7
- Estimated primary values: 190,000,000
- Estimated download bytes: 286,000,000
- Estimated primary bytes: 760,000,000
- Decode path: Little-endian BigTIFF COG (magic 43), 512x512 tiles, LZW (259=5), predictor 1, float32, GDAL_NODATA '-32767'. Read the IFD with stdlib struct, LZW-decode each tile in pure Python (decoder validated during scouting: a 1,048,576-byte tile decoded correctly), crop tile padding at the right and bottom edges, then drop nodata.
- Novelty kind: new_quantity
- Measurement type: glacier_surface_velocity
- Instrument line: its_live_autorift_feature_tracking
- Archive collection: its-live-data.s3.amazonaws.com/velocity_mosaic/v2
- Novelty evidence: novelty.py --url https://its-live-data.s3.amazonaws.com/ --terms its_live 'glacier velocity' 'elevation change': no matches anywhere. No ice-flow velocity family exists (dense_vector_field covers optical flow and PIV, not geophysical speed magnitude mosaics). The datacubes and image-pair granules in the same bucket are int16 (checked .zarray), so this f32 mosaic is the only 32-bit ITS_LIVE velocity material.
- Homogeneity: One product (v2 static mosaic), one field (v magnitude), one 120 m grid convention and one unit. Do not mix in vx/vy (signed), v_error, amplitude or phase. Excluded regions: 01, 05, 09, 14 and 19, which are too large (250 MB to 5 GB compressed) for the cap, and 03, 04, 08 and 17, which push the budget. The probed RGI12 tile had 87.8% valid pixels with q10/q50/q90 = 0.074/0.198/0.399 m/yr and max 14.3.
- Risks: Only 7 samples, and each is a regional mosaic. The bulk of pixels are stable-ground noise near zero, so byte statistics might fall near other smooth f32 geo rasters (gate risk). The license quote is not yet verified. LZW decoding in pure Python over about 230M pixels is slow (minutes) but feasible. Weakest of this set; rank last.
- Probe evidence: The bucket lists anonymously. v.tif sizes: RGI02 130.8 MB, 06 26.8, 07 30.2, 10 29.7, 11 37.3, 12 16.5, 18 15.1. 16 KB header range-GETs give the dimensions: 02 9271x9416, 06 5000x4166, 07 3334x5000, 10 6368x6086, 11 6368x4311, 12 5779x2646, 18 4826x4251. Range-fetched and LZW-decoded one RGI12 tile to get the value distribution.

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_212806_619227.jsonl`).
