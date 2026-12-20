# Hinode EIS (EUV Imaging Spectrometer) Level-0 Raw Spectral Windows: Fe XII 195.12 A Line Window (wavelength x slit-position CCD DN per raster exposure, with ~500 DN pedestal, cosmic-ray hits and coronal line profile), Native Int16 (14-bit CCD ADC), One EIS Level-0 Raster/Study File per Sample (NASA HelioCloud SDAC, 2006-2023)

- Candidate id: `nasa_heliocloud_hinode_eis_l0_fexii195_window_dn_i16`
- Width: int16
- Quantity: Raw EUV CCD counts (DN) in the Fe XII 195.12 A spectral window, i.e. one 2-D (wavelength 32-64 px x slit 240-1024 px) sub-image per exposure row of the Level-0 BINTABLE, in file row order.
- Source: https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=sdac/hinode/eis/level0/
- Resources: https://gov-nasa-hdrl-data1.s3.amazonaws.com/sdac/hinode/eis/level0/2014/03/10/eis_l0_20140310_013038.fits.gz, https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&prefix=sdac/hinode/eis/level0/2012/02/1, http://hinode.nao.ac.jp/en/for-researchers/analysis-guide/instruction-for-hinode-data-users/instruction-for-hinode-data-users.html
- License: Hinode open data policy (JAXA/NAOJ with NASA/STFC/ESA partners), served anonymously by NASA GSFC HelioCloud; same basis as the accepted nasa_heliocloud_hinode_sotsp_stokes_iquv_i16 (LicenseRef-Hinode-Open-Data-Policy)
- License evidence: http://hinode.nao.ac.jp/en/for-researchers/analysis-guide/instruction-for-hinode-data-users/instruction-for-hinode-data-users.html
- License quote: Hinode has an open data policy ... Users of Hinode data are asked not to infringe on the specific topics identified as Ph.D. thesis research. (The NAOJ instructions cover only papers: acknowledgement, instrument references, and a thesis courtesy described as 'rigid rules ... although there is no way of enforcing them'. The accepted Hinode SOT-SP recipe rests on the same policy plus NASA SMD open-data hosting.)
- Natural record: One EIS Level-0 FITS file (eis_l0_YYYYMMDD_HHMMSS.fits.gz = one study/raster execution): the Fe XII 195 window column of every BINTABLE row (exposure), concatenated in row order. Each file is one natural record.
- Estimated samples: 100
- Estimated primary values: 60,000,000
- Estimated download bytes: 650,000,000
- Estimated primary bytes: 120,000,000
- Decode path: gzip (zlib wbits 47), then a FITS primary header (NAXIS=0) and BINTABLE 'DATA'. Parse the TFORMn/TTYPEn/TDIMn cards, compute column byte offsets (I = 2 bytes BE, D = 8 bytes BE, etc.), select the column whose TTYPE matches 'FE XII 195' (for example 'FE XII 195.000'; 195.12 naming variants exist), and read big-endian int16 ('>h'; no TZERO seen) for each row. Pure stdlib only.
- Novelty kind: new_source
- Measurement type: euv_imaging_spectrometer_raw_window
- Instrument line: Hinode EIS (EUV Imaging Spectrometer, MSSL/NRL/NAOJ), short-wave CCD
- Archive collection: NASA HelioCloud gov-nasa-hdrl-data1 sdac/hinode/eis/level0
- Novelty evidence: There is no Hinode EIS recipe, registry or ledger entry (novelty.py --terms 'hinode eis' finds nothing; the only Hinode family is SOT-SP Stokes i16, a different instrument and visible-light spectropolarimetry). A local Strict v2 probe on 4 decoded Fe XII/XI/XIII windows from one 2014 file gives best_bf 1.76, gap -2.72 and top op zl.range_pack. Nearest is itrdb_ring_width_um_u16 at fdist 0.185, then NICER PI at 0.239 and the EM300 range at 0.247; none is a clone. The IRIS FUV frames and other raw_space_frame families are not among the nearest.
- Homogeneity: One instrument (EIS, CCD B short-wave band), one spectral line window (Fe XII 195.12 A, the EIS reference line present in nearly every study), native DN. Window width and slit height vary by study (for example 56x240), but units, lattice and generation are the same. Exclude cal/ (dark and engineering) files and studies without the Fe XII 195 window, and do not mix in other line windows.
- Risks: Rights rest on the Hinode open-data policy (no named license), the same basis as the accepted SOT-SP recipe; a stricter judge could question it. EIS is JAXA-led, with the UK (MSSL) leading the instrument. The window name string varies between studies, so match the regex with care. The probe used one row of one file (4 windows), so the margin is small (fdist 0.185) and should be confirmed on more files. Files are 2-10 MB gz, of which the kept window is about 4-8%, so pick files to stay under the byte cap. Pre-2008 or engineering studies may lack the window. Level-0 includes the CCD pedestal; it is native, but do not subtract it.
- Probe evidence: 2026-12-20. The HelioCloud S3 listing shows sdac/hinode/eis/level0/ for 2006..2023 plus cal/. Samples: 713 files at 7.1 MB average for 2007-06-1*, 990 files at 1.9 MB average for 2012-02-1*. A 400 KB range GET of eis_l0_20140310_013038.fits.gz inflated to 706,820 bytes: BINTABLE with NAXIS1 330325, NAXIS2 50, TFIELDS 39, TFORM6 '13440I' TTYPE6 'FE XII 195.000' TDIM6 '(56,240)'. The decoded window has min 524, max 12644 and 1,733 distinct values, with a pedestal mode around 600.

Proposed by the autocollect scout on 2026-12-20 (transcript `.data/pipeline/logs/scout_16bit/scout.20261220_135643_123755.jsonl`).
