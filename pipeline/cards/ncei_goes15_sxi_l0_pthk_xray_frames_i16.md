# NOAA GOES-15 Solar X-Ray Imager (SXI) Level-0 Full-Disk Soft X-Ray Frames, Thick-Polyimide Filter Coronal-Structure Sequence (PTHK/CS, 588x528, 12-bit DN), Native Int16 FITS (NCEI)

- Candidate id: `ncei_goes15_sxi_l0_pthk_xray_frames_i16`
- Width: int16
- Quantity: Raw 12-bit CCD digital numbers of the full-disk soft X-ray solar corona imaged by the GOES-15 grazing-incidence SXI telescope through the thick polyimide filter; probe frame range 1-4095 with a dark floor ~123-130
- Source: https://www.ncei.noaa.gov/data/goes-solar-xray-imager/access/fits/goes15/
- Resources: https://www.ncei.noaa.gov/data/goes-solar-xray-imager/access/fits/goes15/2014/06/15/SXI_20140615_000015144_AB_15.FTS, https://www.ncei.noaa.gov/data/goes-solar-xray-imager/access/sxi_readme.txt, https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncei.swx:goes_sxi/xml
- License: U.S. Government Public Domain (NOAA/NCEI; 17 U.S.C. 105). The NCEI ISO record lists no use restriction beyond a liability disclaimer and a citation request.
- License evidence: https://www.ncei.noaa.gov/metadata/geoportal/rest/metadata/item/gov.noaa.ncei.swx:goes_sxi/xml
- License quote: Distribution liability: NOAA and NCEI make no warranty, expressed or implied, regarding these data, nor does the fact of distribution constitute such a warranty. ... Cite as: GOES Solar X-Ray Imager (SXI) L1B & L2 data from SWPC. [indicate subset used]. NOAA National Centers for Environmental Information. [access date].
- Natural record: One SXI L0 FITS file (SXI_yyyymmdd_hhmmssfff_AB_15.FTS) = one 588x528 primary-HDU image (~650 KB). Small HASS/SAT_PIX/MISS_PIX extensions are ignored.
- Estimated samples: 400
- Estimated primary values: 124,185,600
- Estimated download bytes: 266,000,000
- Estimated primary bytes: 248,371,200
- Decode path: curl whole .FTS files. Parse primary header cards in pure stdlib. Require BITPIX=16, NAXIS1=588, NAXIS2=528, LEVEL=0, WAVELNTH='PTHK', IMG_CODE='CS'; BLANK=-1 marks missing pixels (count them and fail above a threshold). Read big-endian int16 after the 2880-aligned header and write little-endian int16 (values 0-4095). Pick ~400 PTHK/CS L0 frames evenly across 2010-2020, filtered by a 5.7 KB header range-GET before the full fetch.
- Novelty kind: new_quantity
- Measurement type: solar_xray_image
- Instrument line: goes_sxi_grazing_incidence_ccd
- Archive collection: ncei_goes_solar_xray_imager
- Novelty evidence: novelty.py --url .../goes-solar-xray-imager/access/fits/goes15/ --terms sxi 'soft x-ray' 'x-ray imager': no SXI recipe. Matches are only the same NCEI host and non-imaging soft-X-ray series (GOES-16 XRS irradiance f32, MAST tokamak SXR photodiodes f32). --type solar_xray_image --archive ncei.noaa.gov gives 0/0. Existing 16-bit solar frames are normal-incidence EUV/UV (TRACE 171, AIA, IRIS FUV). SXI is a grazing-incidence soft-X-ray telescope with a low-resolution 12-bit CCD, a dark off-disk field and saturating flare cores.
- Homogeneity: GOES-15 only, Level-0 ('AB') only, one filter/sequence (PTHK thick polyimide, IMG_CODE CS, 20 of 45 sampled headers on 2014-06-15). Exclude BE12a/AR, TM, BE25, GLASS, OPEN frames and L1b 'BA' files. Exposure varies 0.1-1.0 s within the sequence; the builder may narrow to one exposure value.
- Risks: Most pixels sit near the dark floor (~93% <256 in a BE12a probe frame; PTHK frames are expected brighter but this is unverified). That uses the 12-bit range but could look bias-dominated like other raw CCD frames (the earlier dSTORM-vs-NIRCam WEAK rejection shape). The builder should confirm PTHK frames carry substantial >255 content before committing. Possible near-similarity to TRACE/AIA. The license is implicit US-government public domain (no explicit 'Use Constraints: None' card in this record).
- Probe evidence: The fits/goes15/ listing has years 2010-2020 and ~3585 FTS files/day on 2014-06-15 ('AB' L0 ~650 KB, 'BA' L1b ~1.4 MB). One full L0 file (665,280 bytes) decoded: BITPIX 16, 588x528, BLANK=-1, LEVEL 0, values 1-4095, 2811 distinct, mode 123, plus HASS/SAT_PIX/MISS_PIX extensions. Header range-GETs on 45 files gave PTHK/CS 20, BE12a/AR 12, TM/CS 10, TM/AR 1, BE25/TS 1, GLASS/TS 1. The test file was deleted.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_092008_285817.jsonl`).
