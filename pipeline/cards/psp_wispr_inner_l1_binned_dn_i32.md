# Parker Solar Probe WISPR-Inner Heliospheric White-Light Imager Level-1 Frames (NASA HelioCloud SDAC mirror): Onboard-Summed 2x2-Binned 960x1024 APS-CMOS Images in DN, Native Big-Endian Int32

- Candidate id: `psp_wispr_inner_l1_binned_dn_i32`
- Width: int32
- Quantity: WISPR-Inner (DETECTOR=1) Level-1 image DN: onboard sum of NSUMEXP exposures with 2x2 binning (NBIN=4) of the K- and F-corona and stars seen from inside 0.25 AU. The saturation value DSATVAL is 524287 (19-bit), so values routinely exceed the 16-bit range.
- Source: https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&delimiter=/&prefix=sdac/psp_wispr/fits/L1/
- Resources: https://gov-nasa-hdrl-data1.s3.amazonaws.com/?list-type=2&prefix=sdac/psp_wispr/fits/L1/20211120/, https://gov-nasa-hdrl-data1.s3.amazonaws.com/sdac/psp_wispr/fits/L1/20211120/psp_L1_wispr_20211120T071817_V1_1211.fits, https://gov-nasa-hdrl-data1.s3.amazonaws.com/sdac/psp_wispr/fits/L1/20181105/psp_L1_wispr_20181105T000730_V1_2222.fits
- License: CC0-1.0 (NASA science data license; Parker Solar Probe is a NASA-led mission, WISPR built by NRL for NASA)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One WISPR L1 FITS image, a single primary-HDU 960x1024 int32 array (the *_1211.fits inner-telescope binned frames).
- Estimated samples: 160
- Estimated primary values: 157,000,000
- Estimated download bytes: 633,000,000
- Estimated primary bytes: 629,000,000
- Decode path: Pure stdlib FITS: the primary HDU has BITPIX=32, NAXIS1=960, NAXIS2=1024, BSCALE=1 and BZERO=0, and the header ends inside block 7 (data at byte 17280). Read 960*1024 big-endian int32 values with struct and write them little-endian. Discover files with anonymous S3 ListObjectsV2 on gov-nasa-hdrl-data1 (prefix sdac/psp_wispr/fits/L1/YYYYMMDD/). Filter on the _V1_1211.fits suffix, size 3,954,240 bytes, and header DETECTOR=1, NBIN=4. Pin keys and sizes. Optionally keep only one NSUMEXP value. Take about 160 images spread over the perihelion windows of encounters in 2020-2022 (S3 date prefixes: 188 days in 2020, 253 in 2021, 153 in 2022).
- Novelty kind: new_source
- Measurement type: raw_space_frame
- Instrument line: Parker Solar Probe WISPR heliospheric imager (APS CMOS, inner telescope)
- Archive collection: gov-nasa-hdrl-data1.s3.amazonaws.com/sdac/psp_wispr
- Novelty evidence: novelty.py --url .../sdac/psp_wispr/fits/L1/ --terms wispr psp_L1 white-light heliospheric: no WISPR or Parker Solar Probe recipe, registry row, ledger row or downstream family. The same S3 host is used only for other instruments (Hinode SOT-SP, IRIS, TRACE, ICON). The nearest white-light relative is stereo_secchi_cor2a_l0_coronagraph_frames_u16, a 16-bit CCD coronagraph at another width. At 32 bits the raw_space_frame members are the TESS TPF RAW_CNTS stamps and the SDO/AIA synoptic codes, which are a different instrument, scene and dynamic range.
- Homogeneity: One telescope (WISPR-Inner, 13.5-53 deg elongation), one binning mode (2x2, 960x1024) and one data version (V1). In 2021 only V1 is present. In 2018 both V1 and V2 exist, so pin one version and do not mix duplicates. Exclude WISPR-Outer (*_2222) and full-resolution 1920x2048 frames, which have different scale and statistics. NSUMEXP varies (5 and 12 were seen). Restrict to one value if the judge wants a single scale lattice.
- Risks: (1) Width honesty. In the probed 2021-11-20 perihelion image the median is 23,975, 32% of pixels exceed 32767, 6.7% exceed 65535 and the max is 313,979, with 92,759 distinct values. A 2018 full-resolution outer frame was mostly under 65535 (max 188k). Choose binned inner frames near perihelion so the upper bytes are really used, and report the fraction above 65535 in verify. (2) raw_space_frame at 32 bits already has the TESS raw stamps and AIA synoptic, so a smooth-image byte collision is possible. The F-corona gradient, onboard summation and APS fixed-pattern features differ. (3) S3 listing is paginated at 1000 keys, so the builder must follow continuation tokens. (4) The L1 image is 'L1' DN (decompressed and summed), not raw telemetry; treat it as the native archived product.
- Probe evidence: 2026-12-16. Anonymous S3 ListObjectsV2 on gov-nasa-hdrl-data1 prefix sdac/psp_wispr/fits/L1/ returned date folders 20181101 through 2023-01, and 20211120 holds 96 V1_1211 and 96 V1_2222 FITS files of 3,954,240 bytes. A range GET of the header for psp_L1_wispr_20211120T071817_V1_1211.fits showed NAXIS 960x1024, NSUMEXP=5, DETECTOR=1, NBIN=4, DSATVAL=524287 and DATAMAX=313979. Full decode of that one 3.9 MB image: min 1475, p1 2929, median 23975, p99 92559, max 313979, 0 zeros, frac>65535 = 0.067. A 2018-11-05 header (V1_2222) showed BITPIX=32 (32-bit two's complement), 1920x2048 and NSUMEXP=12.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_062302_926050.jsonl`).
