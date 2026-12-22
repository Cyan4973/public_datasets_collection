# NOAA GEFS-Aerosols (GEFSv12 chem, FV3-GOCART; NODD s3://noaa-gefs-pds): Global 0.25-degree Analysis (f000, 00 UTC) of Total Aerosol Optical Depth at 550 nm (AOTK, aerosol type Total, wavelength 545-565 nm), Native GRIB2 Template 5.3 Complex-Packing Integer Codes (nbits 13-16) as UInt16, One Global Field per Sample (2021-2025)

- Candidate id: `noaa_gefs_chem_aod550_total_grib_codes_u16`
- Width: uint16
- Quantity: Per-grid-point unsigned integer code X of the stored GRIB2 message for column total aerosol optical depth at 550 nm from the NOAA GEFS-Aerosols control analysis. Physical AOD = (R + X*2^E)/10^D with per-message R, E, D (realized E 11-14, D 7-8) recorded in the sample index. 1440 x 721 = 1,038,240 values per field, in GRIB scan order.
- Source: https://registry.opendata.aws/noaa-gefs/
- Resources: https://noaa-gefs-pds.s3.amazonaws.com/gefs.20241001/00/chem/pgrb2ap25/gefs.chem.t00z.a2d_0p25.f000.grib2, https://noaa-gefs-pds.s3.amazonaws.com/gefs.20241001/00/chem/pgrb2ap25/gefs.chem.t00z.a2d_0p25.f000.grib2.idx, https://noaa-gefs-pds.s3.amazonaws.com/?list-type=2&prefix=gefs.20241001/00/chem/pgrb2ap25/
- License: NOAA NODD open data (public, no restrictions; attribution requested)
- License evidence: https://raw.githubusercontent.com/awslabs/open-data-registry/main/datasets/noaa-gefs.yaml
- License quote: NOAA data disseminated through NODD are open to the public and can be used as desired. ... NOAA requests attribution for the use or dissemination of unaltered NOAA data.
- Natural record: One GRIB2 message: the complete global 0.25-degree f000 analysis field of total AOD at 550 nm for one 00 UTC GEFS-Aerosols cycle (message 5 of gefs.chem.t00z.a2d_0p25.f000.grib2). Fetched by an HTTP range from the .idx offsets.
- Estimated samples: 180
- Estimated primary values: 186,883,200
- Estimated download bytes: 185,000,000
- Estimated primary bytes: 373,766,400
- Decode path: Pure stdlib. Range-GET the single message using the .idx byte offsets, then walk GRIB2 sections 0-8 and assert discipline 0, grid template 3.0 (1440x721), product template 4.48 (category 20, number 102, total aerosol, 545-565 nm) and data template 5.3 (complex packing, spatial differencing order 2, no bitmap). Unpack the group references, widths and lengths, undo the order-2 differencing, and emit the codes X as little-endian uint16. This is the same algorithm as the accepted noaa_hrrr_conus_sfc_cape_grib_codes_u16 decoder. Reject any message with nbits > 16.
- Novelty kind: new_source
- Measurement type: aerosol_optical_depth_model_field
- Instrument line: NOAA GEFSv12 GEFS-Aerosols (FV3-GOCART) control analysis
- Archive collection: noaa-gefs-pds
- Novelty evidence: novelty.py --url on the noaa-gefs-pds chem prefix with --terms gefs found no URL, recipe, registry, ledger or downstream matches. --type aerosol_optical_depth_model_field and --archive noaa-gefs-pds both return 0. The vocabulary has no aerosol optical depth field at any width. The nearest 16-bit relatives are other GRIB-code families (ecmwf_opendata_ifs_vo500_grib_u16, noaa_hrrr_conus_sfc_cape_grib_codes_u16), which are different quantities with different distributions: AOD is strictly positive and lognormally skewed with plume structure (dust, smoke, sulfate), not symmetric vorticity or CAPE with a zero floor.
- Homogeneity: One quantity (total AOD at 550 nm), one model (GEFSv12 Aerosols control), one cycle (00 UTC), one lead (f000), one grid. Packing scale changes per message (E 11-14, D 7-8, nbits 13-16 across 14 sampled days), as in the accepted ECMWF vo500 recipe, which records R/E/D per sample. If the judge requires one fixed lattice, restrict to messages with E=12, D=8 (the most common pair in probes) and record that rule. The idx label case changed ('Total Aerosol' in 2023 vs 'Total aerosol' in 2024), so match on section 4 contents, not the idx text.
- Risks: (1) Strict v2: the field is smooth at 0.25 degrees and could land near other smooth GRIB-code fields (vo500, OISST i16). The skewed distribution and the code range starting at 0 with variable nbits should separate it, but this was not measured: I did not fetch a full message (about 1 MB). (2) Adaptive per-message packing means the code lattice changes between samples; see homogeneity notes. (3) PM2.5 (PMTF) was rejected as an alternative because nbits reached 17. (4) Chem files exist only from late 2020 onward; earlier dates have no chem directory.
- Probe evidence: Bucket listing: gefs.20241001/00/chem/pgrb2ap25/ has a2d_0p25.f000.grib2 (25.6 MB) plus .idx. The idx lists AOTK 550 nm total as message 5, about 0.95-1.05 MB. Range-read GRIB headers: 2024-10-01 gives template 5.3, R=461955.4, E=13, D=8, nbits 14, no bitmap, 1,038,240 points, product template 4.48 cat 20 num 102. Packing across 2025: nbits 13-16 and E 11-14 for AOD, versus nbits up to 17 for PMTF. A one-byte range GET on gefs.20220101 f000 returned 206. The NODD license is quoted from the AWS registry yaml.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_16bit/scout.20261222_013715_160362.jsonl`).
