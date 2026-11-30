# Mars 2020 Ingenuity Helicopter Downward-Looking Navigation Camera (HELI_NAV) Raw Companded Lossless ECM Frames, 640x480 UInt8

- Candidate id: `nasa_pds_m2020_ingenuity_navcam_ecm_u8`
- Width: uint8
- Quantity: Raw 8-bit companded DN of the Ingenuity helicopter's monochrome navigation camera. It looks straight down at the Martian surface during flight and is used for visual-odometry tracking. Companding uses a lookup table (LUT); onboard compression is lossless. The ECM product is the native UnsignedByte raster; the EDR sibling widens the same 8-bit values to SignedMSB2 and is not used.
- Source: https://planetarydata.jpl.nasa.gov/img/data/mars2020/mars2020_helicam/
- Resources: https://planetarydata.jpl.nasa.gov/img/data/mars2020/mars2020_helicam/data/collection_data_inventory.csv, https://planetarydata.jpl.nasa.gov/img/data/mars2020/mars2020_helicam/data/sol/, https://planetarydata.jpl.nasa.gov/img/data/mars2020/mars2020_helicam/data/sol/00120/ids/edr/heli/HNM_0120_0677593535_236ECM_N0080001HELI00496_0000LUJ05.xml, https://planetarydata.jpl.nasa.gov/img/data/mars2020/mars2020_helicam/data/sol/00120/ids/edr/heli/HNM_0120_0677593535_236ECM_N0080001HELI00496_0000LUJ05.IMG
- License: LicenseRef-NASA-SMD-Open-Data (public NASA PDS mission data, PDS Imaging Node)
- License evidence: https://science.nasa.gov/researchers/science-data/science-information-policy/
- License quote: NASA SMD Scientific Information Policy: information produced from SMD-funded scientific research is to be made publicly available and openly shared. The archive pages link the JPL image policy (http://www.jpl.nasa.gov/imagepolicy/), which says images and data on JPL public sites may be used for any purpose without prior permission. Same rights basis as the accepted nasa_pds_juno_junocam_perijove_rgb_framelets_u8 and nasa_pds_cassini_iss_nac_lut8_raw_u8.
- Natural record: One navcam ECM frame = one sample: a 480x640 UnsignedByte raster (307,200 values) at the PDS4 Array_2D_Image offset (15,360 in the probed product). Take a bounded subset spread evenly across the ~70 flight sols (every k-th frame per flight) to avoid near-duplicate consecutive frames.
- Estimated samples: 400
- Estimated primary values: 122,880,000
- Estimated download bytes: 140,000,000
- Estimated primary bytes: 122,880,000
- Decode path: Parse the sibling PDS4 .xml with xml.etree. Check title 'HELI_NAV ECM', UnsignedByte, Line=480, Sample=640, onboard_compression_type Lossless and sample_bits 8. Take the Array_2D_Image offset, slice 307,200 bytes from the .IMG and write uint8. No decompression is needed. Discover files through sol/NNNNN/ids/edr/heli/ listings (HNM_*ECM*.IMG; filenames carry a version suffix such as LUJ05).
- Novelty kind: new_source
- Measurement type: raw_space_frame
- Instrument line: mars2020_ingenuity_heli_nav
- Archive collection: nasa_pds_imaging_mars2020_helicam
- Novelty evidence: novelty.py --url mars2020_helicam and the terms 'Ingenuity helicopter helicam' give no matches in recipes, registry, ledger or downstream. No Mars 2020 helicopter product is in the corpus; the Mars 2020 items are nasa_pds_mastcamz_raw_i16 (baseline rover mast camera, 16-bit) and the SuperCam microphone i16. raw_space_frame has 10 members; this would be the first camera from an aerial vehicle on another planet and the first low-altitude downward-looking navigation sensor.
- Homogeneity: One instrument (HELI_NAV mono), one product type (ECM, companded, lossless, 8-bit, 640x480) and one nadir geometry. Exclude the RTE colour camera (hsf_*, JPEG and demosaiced), the EDR/FDR/RAD/RAF/RZS derivatives and the browse products.
- Risks: (1) Byte-level redundancy is the main risk. Natural-terrain 8-bit imagery has gone WEAK against downstream cov_hillshade, nasa_pds_themis_ir_mosaic_u8 and EBSD (the AIGID, sidescan and OCT cases). Raw companded noise, motion blur and the rotor shadow may separate it, as with the accepted Cassini ISS LUT8 and JunoCam families; my estimate is about 50/50. (2) Frames within a flight are near-duplicates at about 30 fps, so subsample across flights. (3) Some frames are on-ground or saturated and may need filtering. (4) The population is 5,566 ECM frames (~1.7 GB), so a bounded subset is required.
- Probe evidence: The inventory CSV (34,986 lidvids) has 5,566 hnm ECM, 5,566 hnm EDR and 267 hsf (RTE colour) products. 74 sol directories are listed. In the sol 00120 listing, ECM .IMG files are 315 K and EDR files 618 K. The ECM label shows title 'Mars2020 HELI_NAV ECM Observational Product', UnsignedByte, 480x640, offsets 0/9600/15360, Lossless, sample_bits 8, Companded. The EDR label shows SignedMSB2 with sample_bit_mask 2#0000000011111111#. No payload bytes were fetched.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_021107_683326.jsonl`).
