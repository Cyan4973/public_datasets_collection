# ncei_km0405_em120_seabed_image_amplitude_i8

- Date: 2026-12-20
- Status: rejected
- Candidate dataset: R/V Kilo Moana KM0405 Kongsberg EM120 old-format seabed-image ('S', 0x53) per-beam backscatter amplitudes, native int8 at 0.5 dB, one sample per raw survey-line file
- Source: NOAA NCEI multibeam archive, https://data.ngdc.noaa.gov/platforms/ocean/ships/kilo_moana/KM0405/multibeam/data/version1/MB/ (179 em120-*.mb56.gz files, 689,929,627 bytes). ISO record gov.noaa.ngdc.mgg.multibeam:KM0405_Multibeam; no reuse restriction.
- Why it looked promising: native 8-bit sonar backscatter from a 12 kHz deep-water sonar using the old datagram format. It is a different quantity from the accepted EM302 water-column int8 and EM2040 seabed-image int16 families. The license is clean and the screening probe found its nearest 8-bit family at fdist 0.30.
- Failure class: not novel (Strict v2 clone)
- What happened: download, build and verify all passed: 179 samples, 163,873,163 int8 values, no 'S' datagram skipped, every sample matched byte for byte. gate.py also passed with no warnings. Then `strict_v2.py gate` returned verdict WEAK: the only primary series meets all four clone criteria against the RSTN SRS radio-spectrogram band A family. The screener had asked to stop rather than repackage if this happened.
- Evidence: the nearest match is tr_ood:srs_band_a_25_75mhz_u8: fdist 0.1339, d_bf 0.0376, c_top3 0.0798, gap_new -0.67 vs gap_existing -2.76. The second is local noaa_rstn_sagamore_hill_srs_spectra_u8:srs_band_a_25_75mhz_u8: fdist 0.137, d_bf 0.0325, c_top3 0.0748, gap -3.36. The next neighbours are not clones: cov_hillshade 0.19, ncei_healy EM122 quality factor 0.21. noaa_wcsd_em302_water_column_i8 is not in the top 8.
- Logs: .data/logs/ncei_km0405_em120_seabed_image_amplitude_i8/{build,verify}.latest.log; .data/pipeline/logs/ncei_km0405_em120_seabed_image_amplitude_i8/download.20261220_004818.log; /tmp/autocollect/ncei_km0405_em120_seabed_image_amplitude_i8/strict_v2.json
- Decision: reject. The physical quantity is distinct, but the compression and feature behaviour duplicate an existing 8-bit family. The recipe is not repackaged.
- Retry conditions: only if the Strict v2 thresholds or the reference pool change so that this series no longer clones srs_band_a_25_75mhz_u8. Splitting or reshaping the same amplitudes to dodge the gate is not acceptable.
