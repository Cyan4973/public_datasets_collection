# FAO Gridded Livestock of the World v4 (GLW4, 2015, Harvard Dataverse, CC0): Global 5-Arc-Minute Livestock Head Counts per Pixel for 8 Species, Areal-Weighted (Aw, Piecewise-Constant) and Dasymetric (Da) Rasters, Native Float32 GeoTIFF

- Candidate id: `dataverse_fao_glw4_2015_livestock_heads_f32`
- Width: float32
- Quantity: Animals (heads) per 5-arc-minute pixel from subnational 2015 census statistics. Series aw: census totals spread uniformly over each admin unit, giving runs of identical values. Series da: totals redistributed by a random-forest model, giving continuous heavy-tailed values.
- Source: https://dataverse.harvard.edu/dataset.xhtml?persistentId=doi:10.7910/DVN/LHBICE
- Resources: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/LHBICE, https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/VZOYHM, https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/CIVCPB, https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/I1WCAB, https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/SXHLF3, https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/JJGCTX, https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/YYG6ET, https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/S9ONXV, https://dataverse.harvard.edu/api/access/datafile/6769711, https://dataverse.harvard.edu/api/access/datafile/6769710
- License: CC0-1.0
- License evidence: https://dataverse.harvard.edu/api/datasets/:persistentId/?persistentId=doi:10.7910/DVN/LHBICE
- License quote: Dataverse API latestVersion.license for all 8 GLW4-2015 datasets: {"name": "CC0 1.0", "uri": "http://creativecommons.org/publicdomain/zero/1.0", "rightsIdentifier": "CC0-1.0"}. Files are unrestricted with no guestbook: an anonymous range GET returned 206.
- Natural record: One species-method GeoTIFF (5_<Sp>_2015_Da.tif or 6_<Sp>_2015_Aw.tif), 4320x2160, float32, LZW strips, nodata -3.4e38. 8 samples per series.
- Estimated samples: 16
- Estimated primary values: 35,000,000
- Estimated download bytes: 113,800,000
- Estimated primary bytes: 140,000,000
- Decode path: curl -fL the pinned datafile IDs (Da: 6769711, 6769626, 6769654, 6770179, 6786792, 6769681, 6769696, 6769700; Aw: 6769710, 6769629, 6769651, 6770182, 6786789, 6769686, 6769692, 6769705). Pure stdlib parses the TIFF IFD and applies an LZW decoder (no predictor), validated on live strips. Unpack '<4320f', drop nodata, and emit valid cells in row-major order as float32 LE. Exclude the 2010 rasters, which are native float64.
- Novelty kind: new_quantity
- Measurement type: gridded_livestock_density
- Instrument line: FAO GLW4 subnational livestock census disaggregation (areal-weighting and random-forest dasymetric, 5 arc-min)
- Archive collection: harvard_dataverse_fao_glw
- Novelty evidence: novelty.py --terms livestock returns nothing anywhere. No registry or ledger mention of the GLW DOIs. No livestock type in the vocabulary. The closest are gridded_population_count (f64 only) and geo_product_raster. Proposed new type: gridded_livestock_density.
- Homogeneity: All 16 rasters share grid, dtype, unit, year, version and compression, verified by IFD probes on 16 of 16. The Aw and Da methods are separate regimes and go in separate series. Species are separate samples.
- Risks: Only 8 samples per series (source-limited). The Da series may be a Strict v2 clone of smooth geo rasters; keep Aw if so. Aw runs are broken slightly by per-row cell-area changes. Values are modelled disaggregations, but the native published product. Dataverse may rate-limit.
- Probe evidence: Dataverse API: CC0 on all 8; sizes Da 5.3-10.2 MB, Aw 2.9-6.2 MB. All 16 IFDs: 4320x2160, 32 bps, LZW, SampleFormat 3. Strip decode: cattle Da row 600 had 1950 valid and 1875 distinct values; cattle Aw row 900 had 1120 valid and 422 distinct, with runs of 1430.157. The 2010 Aw is 64-bit.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_092809_644598.jsonl`).
