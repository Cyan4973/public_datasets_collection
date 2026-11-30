# STEREO-Ahead SECCHI COR2 White-Light Coronagraph Level-0 Total-Brightness Frames (double-exposure 'd4' 2048x2048, 14-bit DN), Native UInt16 FITS (NASA STEREO Science Center)

- Candidate id: `stereo_secchi_cor2a_l0_coronagraph_frames_u16`
- Width: uint16
- Quantity: Thomson-scattered white-light coronal brightness (K+F corona, 2.5-15 Rsun) recorded by the COR2 externally-occulted coronagraph CCD, raw DN after onboard ICER decompression; BITPIX=16 with BZERO=32768 (unsigned), probe frame DATAMIN 2048, DATAMAX 12564, DATAZER 0, DATASAT 0
- Source: https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/
- Resources: https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/20240101/20240101_002330_d4c2A.fts, https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/20090615/, https://stereo-ssc.nascom.nasa.gov/data/ins_data/secchi/L0/a/img/cor2/20200301/
- License: CC0-1.0 (NASA Science Data license for NASA-led mission data; STEREO is a NASA Solar Terrestrial Probes mission)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One COR2-A L0 FITS file = one 2048x2048 total-brightness image (SEB_PROG='DOUBLE', POLAR=1001, N_IMAGES=3, SUMMED=1, IPSUM=1), filename suffix d4c2A.fts, 8.0 MB
- Estimated samples: 60
- Estimated primary values: 251,658,240
- Estimated download bytes: 504,000,000
- Estimated primary bytes: 503,316,480
- Decode path: curl the whole .fts file (8,395,200 bytes). Parse 80-char FITS header cards in pure stdlib. Require BITPIX=16, NAXIS1=NAXIS2=2048, BZERO=32768, BSCALE=1, SEB_PROG='DOUBLE', POLAR=1001, IPSUM=1, NMISSING=0. Read the big-endian int16 array after the 2880-aligned header, add 32768 to get uint16 DN, and write little-endian uint16. Pick ~60 d4c2A files spread evenly over 2007-2026 (one day per ~4 months, first full-size d4 frame of the day), selected by listing day directories and filtering on size 8.0M plus a header check.
- Novelty kind: new_modality
- Measurement type: coronagraph_white_light_image
- Instrument line: stereo_secchi_cor2_ccd
- Archive collection: stereo-ssc.nascom.nasa.gov secchi L0
- Novelty evidence: novelty.py --url .../secchi/L0/a/img/cor2/ --terms secchi coronagraph cor2: no SECCHI or coronagraph recipe, registry row, ledger row or downstream family. The only STEREO material is stereo_a_impact_mag_rtn_bfield_f32 (in-situ magnetometer, 32-bit). --type coronagraph_white_light_image --archive stereo-ssc.nascom.nasa.gov gives 0/0. Existing 16-bit solar imagers (TRACE 171 EUV, IRIS FUV, SDO AIA, Hinode SP Stokes) are disk/limb EUV/UV/spectral frames. A white-light occulted coronagraph is different: dark occulter disk, steep radial brightness gradient, streamers and CMEs, star field, 14-bit DN with a bias floor near 2048.
- Homogeneity: Only STEREO-A COR2 full-resolution 2048x2048 'd4' total-brightness (double-exposure, polarizer 0+90) frames with SUMMED=1 and IPSUM=1. Exclude d7 frames (256x256, ~150 KB), binned d4 variants (149K/2.0M), polarized sequences and STEREO-B. One instrument, one detector, one onboard mode, one unit (DN).
- Risks: Onboard ICER lossy compression (COMPFACT ~14) shapes the fine-scale statistics; that is still the native L0 product. zlsim may find another smooth 14-bit u16 camera family (TRACE/AIA/NIRCam) close; the occulter, radial gradient and bias level argue against it. Some headers note 'Error in Status1 location detected in idecomp', so the builder should drop frames with NMISSING>0 or large DATAZER. Exposure varies slightly (~6 s). The stereo-ssc server is slow (listings take 10-60 s), so listings need retries.
- Probe evidence: Listing a/img/ shows cor1/cor2/euvi/hi_1/hi_2. cor2/20240101/ lists d4c2A.fts at 8.0M and d7c2A.fts at ~150K. A 23 KB range GET of the 20240101_002330_d4c2A.fts header gave BITPIX=16, NAXIS1=NAXIS2=2048, BZERO=32768 ('Data is Unsigned Integer'), SEB_PROG='DOUBLE', POLAR=1001, N_IMAGES=3, DATAMIN=2048, DATAMAX=12564, DATAZER=0, DATASAT=0, NMISSING=0, BUNIT='DN'. Days 20090615 (48 d4 at 8.0M), 20121015 (70) and 20200301 (73) confirm a stable product. HI-1 L0 was checked and is BITPIX=32 (excluded).

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_16bit/scout.20261130_092008_285817.jsonl`).
