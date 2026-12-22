# noaa_myrorss_merged_llshear_azimuthal_shear_f32

- Date: 2026-12-21
- Status: rejected
- Candidate dataset: NOAA MYRORSS MergedLLShear/00.25 (0-2 km merged azimuthal shear). WDSS-II SparseLatLonGrid run values as float32. 216 CONUS mosaics near 21:00 UTC on days 03/08/13/18/23/28 of each month, 2009-01..2011-12.
- Source: s3://noaa-oar-myrorss-pds (https://noaa-oar-myrorss-pds.s3.amazonaws.com/). Anonymous access, open data under NOAA NODD terms.
- Why it looked promising: It is a native float32 radar-derived kinematic field (s^-1). No azimuthal-shear or MYRORSS family exists in datasets/. The download is bounded (220 MB) and the files decode cleanly from netCDF-3 CDF2 with pure stdlib.
- Failure class: not novel (Strict v2 clone)
- What happened: The download, build, verify and gate.py all passed. Output: 216 samples, 41,708,463 values, 166,833,852 bytes, median 183,550 values per sample. The -99900/-99901 sentinels were kept as native values, and MissingData is 8.0% overall. `tools/autocollect/zlsim.py gate` (Strict v2) returned WEAK: the only primary series is redundant with `tr_ood:vertex_normal_f32`.
- Evidence: Measured against `tr_ood:vertex_normal_f32`:
  - fdist 0.1236, under 0.15.
  - d_bf 0.0188, under 0.05. best_bf is 1.4407 here and 1.4681 there.
  - c_top3 0.0275, under 0.10.
  - gap_new -0.79% and gap_existing -3.49%. The difference is 2.70 points, under 3.0.
  - Top operation zl.field_lz.
  - Other near neighbours: nd:h1 phielec (fdist 0.105), local polyhaven vertex_normal_f32 (0.141), nd:h1 eta_j (0.149), CMS Electron_mvaFall17V2noIso (0.159).
  - Report: /tmp/autocollect/noaa_myrorss_merged_llshear_azimuthal_shear_f32/zlsim.json
- Logs: .data/logs/noaa_myrorss_merged_llshear_azimuthal_shear_f32/{build,verify}.latest.log; .data/pipeline/logs/noaa_myrorss_merged_llshear_azimuthal_shear_f32/download.20261221_231744.log
- Decision: Rejected. The bytes compress like existing small signed float families (vertex normals, HEP angles). Dropping the sentinels was rejected because it would only shift the ratio without changing the physical content, so it would be gate gaming rather than new material.
- Retry conditions: Retry only if the Strict v2 thresholds or the comparison pool change so this series no longer matches vertex_normal_f32. That would mean re-running zlsim gate on the existing staging recipe (fdist >= 0.15, d_bf >= 0.05 or a gap difference >= 3 points). Other MYRORSS products (for example MESH or reflectivity, likely u16/f32 with a different structure) need a separate candidate and their own Strict v2 measurement.
