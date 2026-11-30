# its_live_v2_glacier_velocity_mosaic_f32

- Date: 2026-11-29
- Status: rejected
- Candidate dataset: NASA MEaSUREs ITS_LIVE v2 static regional glacier surface-velocity mosaics (120 m, velocity magnitude v, float32), RGI regions 02, 06, 07, 10, 11, 12, 18
- Source: https://its-live-data.s3.amazonaws.com/velocity_mosaic/v2/static/cog/ITS_LIVE_velocity_120m_RGI<NN>A_0000_v02_v.tif. License CC0 1.0 per https://its-live-data.s3.amazonaws.com/README.html: "The use of the ITS_LIVE data falls under the terms and conditions of the Creative Commons Zero (CC0) 1.0 Universal license."
- Why it looked promising: there is no glacier or ice-flow velocity family in the corpus, and the data is native float32 COG rasters (LZW, Predictor 1, SampleFormat 3) under a clean CC0 license with a small 286 MB download.
- Failure class: byte-level breadth (zlsim WEAK, redundant)
- What happened: the download (7 files, 286,300,630 bytes, ETag-checked), build, verify and gate.py all passed. The build produced 7 samples with 45,003,735 values and 180,014,940 bytes; valid fractions were 0.11 to 0.27 and there were no NaN pixels. `zlsim.py gate` then rated the only primary series redundant. It matches local:yearpredictionmsd_uci:msd_feat_021 at distance 0.0499 (threshold 0.05) with compression loss +0.016 (threshold 0.03), and its own compression ratio is 1.286. The bytes are dominated by stable-ground tracking noise: 96 to 98% of valid pixels are under 1 m/yr in 5 of the 7 regions. To the compressor this looks like noisy generic float feature columns.
- Evidence: /tmp/autocollect/its_live_zlsim.out (zlsim gate JSON, verdict WEAK, exit 3); the nearest neighbours are YearPredictionMSD feature columns msd_feat_014 to msd_feat_023 at distances 0.044 to 0.064.
- Logs: .data/logs/its_live_v2_glacier_velocity_mosaic_f32/build.latest.log, verify.latest.log; .data/pipeline/logs/its_live_v2_glacier_velocity_mosaic_f32/download.20261129_215730.log
- Decision: rejected. Keeping NoData would make the samples fill-dominated, and re-selecting regions only to clear a 0.0001 distance margin would be gaming the check, so neither is a legitimate repair.
- Retry conditions: retry only with ITS_LIVE material whose bytes differ measurably from the existing families under zlsim.py gate (for example a different, natively stored product or field), or if the similarity library or thresholds change so that this series measures OK.
