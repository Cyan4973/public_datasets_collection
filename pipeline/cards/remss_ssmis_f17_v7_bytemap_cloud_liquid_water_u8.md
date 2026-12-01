# Remote Sensing Systems DMSP F17 SSMIS Version-7 Daily Ocean Bytemaps: Native 8-bit Columnar Cloud Liquid Water Codes (0.01 mm/count, offset -0.05 mm, 0.25-deg grid, ascending+descending passes), One Daily File per Sample, UInt8

- Candidate id: `remss_ssmis_f17_v7_bytemap_cloud_liquid_water_u8`
- Width: uint8
- Quantity: Atmospheric columnar cloud liquid water path over ice-free ocean retrieved from passive microwave radiometry (RSS V7 algorithm); clw_mm = IVAL*0.01 - 0.05 (codes 0-250, negative-retrieval noise around code 5 in clear sky); 251-255 flags
- Source: https://www.remss.com/missions/ssmi/
- Resources: https://data.remss.com/ssmi/f17/bmaps_v07/, https://data.remss.com/ssmi/f17/bmaps_v07/y2012/m01/f17_20120101v7.gz, https://data.remss.com/ssmi/ssmi_support/readme_ssmi_v7.txt, https://data.remss.com/ssmi/ssmi_support/python/ssmis_daily_v7.py, https://data.remss.com/ssmi/ssmi_support/verify/
- License: Remote Sensing Systems terms of data use (NASA-sponsored product): permission granted to use data in research and publications with the SSM/I statement; no explicit CC license
- License evidence: https://www.remss.com/support/terms-of-use
- License quote: Permission is granted to use these data and images in research and publications when accompanied by the appropriate instrument- or product-specific statements ... SSM/I Statement: SSM/I data are produced by Remote Sensing Systems and sponsored by NASA. Data are available at www.remss.com
- Natural record: One RSS daily bytemap file f17_YYYYMMDDv7.gz = one UTC day of F17 SSMIS ocean coverage, gzip of a raw 1440x720x5x2 uint8 array (layout [pass][variable(time,wind,vapor,cloud,rain)][lat][lon]); sample = the cloud layer (index 3) of both passes, valid ocean cells only (251-255 dropped), in file order
- Estimated samples: 120
- Estimated primary values: 110,000,000
- Estimated download bytes: 225,000,000
- Estimated primary bytes: 110,000,000
- Decode path: curl .gz daily files (~1.8 MB each; 1st of each month 2007-01..2016-12, listing-driven); Python gzip -> validate length 1440*720*5*2 = 10,368,000; cloud layer for pass p at offset (p*5+3)*1036800, 1,036,800 bytes; keep codes <=250, drop 251-255; write raw uint8. Cross-check against RSS verify files in ssmi_support/verify/.
- Novelty kind: new_quantity
- Measurement type: passive_microwave_cloud_liquid_water_path
- Instrument line: DMSP F17 SSMIS conical-scanning microwave imager/sounder (RSS V7 ocean algorithm)
- Archive collection: Remote Sensing Systems data.remss.com bytemaps
- Novelty evidence: novelty.py --url https://data.remss.com/ssmi/f17/bmaps_v07/ --terms ssmis 'cloud liquid water' 'water vapor': no URL, registry, ledger or downstream matches (only MOD21 emissivity mentions 'water vapor' in passing). Vocabulary has no cloud liquid water / passive-microwave geophysical retrieval type; nearest are ATMS SDR brightness temperatures u16 and Juno MWR counts u16 (raw radiances, not retrieved hydrometeor path).
- Homogeneity: Single platform/sensor (DMSP F17 SSMIS), single algorithm version (RSS V7), single quantity/scale (0.01 mm/count, -0.05 mm offset), daily files only (exclude _3day/weekly/monthly averages). Do not mix F16/F18 or SSM/I platforms or AMSR/GMI cloud products.
- Risks: (1) Same RSS rights question as the QuikSCAT candidate (research-and-publications permission, no explicit CC); outcomes are correlated. (2) Same archive as the QuikSCAT candidate - if one is accepted the judge may weigh archive concentration, though instrument, physics and quantity differ. (3) zlsim: skewed low-code distribution with cloud-scale structure could approach OLCI chlorophyll or SEVIR VIL statistics; unmeasured. (4) F17 SSMIS had known instrument anomalies in later years; restricting to 2007-2016 avoids late-life degradation.
- Probe evidence: Listing /ssmi/f17/bmaps_v07/ live with y2006..y2026 and weeks/; y2012/m01 lists f17_20120101v7.gz 1,842,863 B. One-byte range GET with -L -> HTTP 206, 1 byte. ssmis_daily_v7.py: _shape (2,5,720,1440); index cloud=3; scale 0.01; offset -0.05; valid range -0.05..2.45 mm; flags land/ice/nodata via codes 251-255. readme_ssmi_v7.txt: 'read_ssmi_day returns a 1440x720x5x2 ... ocean surface winds, atmospheric columnar water vapor, cloud liquid water, and rain rate'.

Proposed by the autocollect scout on 2026-12-01 (transcript `.data/pipeline/logs/scout_8bit/scout.20261201_004551_440638.jsonl`).
