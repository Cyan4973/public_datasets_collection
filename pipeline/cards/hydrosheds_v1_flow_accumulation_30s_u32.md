# HydroSHEDS v1 Continental Flow-Accumulation Rasters (30 arc-second, upstream cell counts), Native UInt32 GeoTIFF

- Candidate id: `hydrosheds_v1_flow_accumulation_30s_u32`
- Width: uint32
- Quantity: Flow accumulation: the number of upstream grid cells draining through each 30-arc-second cell, from the HydroSHEDS conditioned SRTM-derived flow-direction grid. Values follow a heavy-tailed power law: most cells are 0-10, river channels reach 10^4-10^7, and large basins need more than 16 bits.
- Source: https://www.hydrosheds.org/products/hydrosheds
- Resources: https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_af_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_as_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_au_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_eu_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_na_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_sa_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_ar_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_si_acc_30s.zip, https://data.hydrosheds.org/file/hydrosheds-v1-acc/hyd_gr_acc_30s.zip, https://data.hydrosheds.org/file/technical-documentation/HydroSHEDS_TechDoc_v1_4.pdf
- License: HydroSHEDS v1 License Agreement: core data free for non-commercial and commercial use, with attribution
- License evidence: https://data.hydrosheds.org/file/technical-documentation/HydroSHEDS_TechDoc_v1_4.pdf
- License quote: 7.1 License agreement: All core data of HydroSHEDS version 1 (as described in this document and defined in Appendix A) are free for non-commercial and commercial use. (Product page: 'The core products of HydroSHEDS v1 are freely available for scientific, educational and commercial use.')
- Natural record: One continental flow-accumulation raster (hyd_<region>_acc_30s.tif, the single GeoTIFF inside each zip). The sample is the valid (non-nodata) cells in row-major order, with nodata 4294967295 (ocean or outside the region) removed under a documented missing-value policy.
- Estimated samples: 6
- Estimated primary values: 180,000,000
- Estimated download bytes: 151,000,000
- Estimated primary bytes: 720,000,000
- Decode path: The ZIP stores the GeoTIFF uncompressed (method 0; au: 14,400,849 bytes at local-header offset 48), so stdlib zipfile works. The GeoTIFF is classic little-endian, 128x128 tiles, LZW (259=5), predictor 1, BitsPerSample 32, SampleFormat 1 (uint), GDAL_NODATA '4294967295'. au is 10320x9720 pixels at 0.0083333 deg (lon 94-180 E, lat 25 N to 56 S). A pure-Python TIFF-LZW decoder (about 40 lines, MSB-first, early change) was validated on an ITS_LIVE tile during scouting. Drop nodata cells and emit little-endian uint32 per region.
- Novelty kind: new_quantity
- Measurement type: flow_accumulation_raster
- Instrument line: hydrosheds_srtm_hydrography
- Archive collection: data.hydrosheds.org/hydrosheds-v1-acc
- Novelty evidence: novelty.py --url https://data.hydrosheds.org/file/hydrosheds-v1-acc/ --terms hydrosheds 'flow accumulation': no matches in recipes, registry, ledger, downstream or downstream registry. The vocabulary has no hydrography or drainage-network raster. Nearest are dem_elevation_raster (i16) and geo_product_raster, whose content is smooth fields or class codes, not power-law accumulation counts. As integer topology-derived counts, the byte statistics (mostly tiny values with rare multi-million spikes along channels) should differ sharply from any accepted 32-bit family.
- Homogeneity: One product (HydroSHEDS v1 ACC), one resolution (30 s; do not mix with 15 s or 3 s) and one unit (cell count). Regions differ only geographically. Default set: the six core regions af, as, au, eu, na, sa (56 S to 60 N). Add ar, si and gr only if the measured valid-cell total stays under 1 GB, since high-latitude cells are smaller and inflate the counts.
- Risks: Few natural samples (6-9 continental rasters, each large); the source has no finer natural record at this resolution. Without nodata removal the full rasters would total about 3 GB, so valid-cell extraction is mandatory; the builder must document it as the missing-value policy and verify it. Pure-Python LZW on about 100M pixels per region costs minutes per region, which is acceptable. The top byte is always zero (max about 7M cells), but values routinely exceed the u16 range along every major river.
- Probe evidence: HEAD sizes of the 30 s zips: af 32.0 MB, ar 18.7, as 27.0, au 14.9, eu 29.4, gr 12.9, na 23.0, sa 19.9, si 29.8 (about 208 MB in total). A 64 KB tail range-GET of the au zip shows the central directory: hyd_au_acc_30s.tif, stored, 14,400,849 bytes, plus the TechDoc PDF. Parsed the TIFF IFD via range GET at offset 48+2,660,086: 10320x9720 pixels, 32-bit uint, LZW, 128-pixel tiles, nodata 4294967295. License text was extracted from the TechDoc PDF (475 KB).

Proposed by the autocollect scout on 2026-11-29 (transcript `.data/pipeline/logs/scout_32bit/scout.20261129_212806_619227.jsonl`).
