# Hinode SOT Spectro-Polarimeter (SP) Fe I 630 nm Stokes I/Q/U/V Slit Spectra (HAO CSAC Level-1 SP3D, 112 wavelengths x 384 slit pixels x 4), Native Int16 (HelioCloud SDAC)

- Candidate id: `nasa_heliocloud_hinode_sotsp_stokes_iquv_i16`
- Width: int16
- Quantity: Solar spectropolarimetric Stokes profiles: per slit exposure, intensity I (positive, ~3.5k-16k counts, bit-shifted per SPBSHFT) and the polarization states Q, U, V (signed, centered near 0, ranges about ±800 to ±4000). They encode the Zeeman-induced polarization of the Fe I 630.15/630.25 nm lines, i.e. photospheric vector magnetic fields.
- Source: https://www2.hao.ucar.edu/csac/csac-data/sp-data-description
- Resources: https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=sdac/hinode/sot/level1hao/, https://gov-nasa-hdrl-data1.s3.amazonaws.com/sdac/hinode/sot/level1hao/2014/01/01/SP3D/20140101_032208/SP3D20140101_032221.1C.fits
- License: Hinode open data policy (JAXA/NAOJ/NASA/STFC mission; public anonymous NASA GSFC HelioCloud bucket); acknowledgement requested
- License evidence: https://www2.hao.ucar.edu/csac/csac-data/sp_dois
- License quote: HAO CSAC: "Hinode has an open data policy with the following" [acknowledgement instructions]. NAOJ 'Instruction for Hinode data users': rules are acknowledgement, instrument-paper citation and thesis-topic courtesy, "although there is no way of enforcing them"; the data are served anonymously from NASA HelioCloud like the accepted IRIS/TRACE recipes.
- Natural record: One SP slit-exposure FITS file (one raster step): a 3-D int16 image [4 Stokes][384 slit pixels][112 wavelengths] = 172,032 values. Restrict to one observing mode with NAXIS2=384 (other maps use other slit lengths).
- Estimated samples: 1,000
- Estimated primary values: 172,032,000
- Estimated download bytes: 366,000,000
- Estimated primary bytes: 344,064,000
- Decode path: curl the pinned FITS files (uncompressed, BITPIX 16, big-endian). Parse 80-char header cards to END, align to 2880, read NAXIS1*NAXIS2*NAXIS3 int16 (>h) and write LE int16. Check BITPIX=16, NAXIS1=112, NAXIS2=384, NAXIS3=4, INSTRUME='SOT/SP' and record SPBSHFT/BITCOMP. Pure stdlib.
- Novelty kind: new_quantity
- Measurement type: solar_spectropolarimetry
- Instrument line: hinode_sot_sp_fe630_hao_level1
- Archive collection: nasa_heliocloud_sdac_hinode
- Novelty evidence: There is no spectropolarimetry or Stokes-profile family at any width. The 'stokes' term hits only EHT visibilities f32, WMAP maps f32 and Navier-Stokes CFD. The nearest local family is the IRIS level-1 FUV spectrograph CCD frames (intensity only, Rice-compressed i16, same HelioCloud bucket but a different mission, instrument and quantity). Here 3 of the 4 planes are signed, zero-centred polarization signals, statistically unlike intensity frames. novelty.py --type solar_spectropolarimetry: no members.
- Homogeneity: One instrument (SOT/SP), one processing (HAO Level-1 SP3D), one line pair (Fe I 630 nm), one slit-length mode (384 px), 112 spectral samples. Take whole slit files from ~10-15 complete raster maps rather than mixing slit lengths (512/1024) or fast/normal map modes. Keep the full IQUV cube per file as the natural record; do not split by Stokes.
- Risks: Rights: Hinode states an 'open data policy' with requested acknowledgements but no CC licence. The screener may view this as weaker than the NASA-SMD basis used for IRIS/TRACE (Hinode is JAXA-led; NASA is a partner and hosts the copy). Values in I are bit-shifted (SPBSHFT=1), so different SPBSHFT settings across maps must not be mixed; pin it. File sizes vary by mode, so the recipe must filter on header NAXIS2. Mode and day selection must be pinned to fixed keys.
- Probe evidence: Anonymous S3 listing works: sdac/hinode/sot/{level0,level1hao,level2hao}/YYYY/MM/DD/SP3D/<map>/. Counted 2014-01-01: 4,587 FITS (2.04 GB, 7 maps); 2014-01-02: 2,998 FITS (1.40 GB, 4 maps). Fetched one 365,760-byte file: BITPIX 16, NAXIS 112x384x4, TELESCOP HINODE, INSTRUME SOT/SP, SPBSHFT 1. Decoded stats: I 3573..16264 (8,776 distinct), Q -1936..810, U -821..698, V -3243..3908 (medians ~0).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_055947_281440.jsonl`).
