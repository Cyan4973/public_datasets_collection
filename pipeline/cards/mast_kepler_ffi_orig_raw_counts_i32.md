# Kepler Prime Mission Uncalibrated Full-Frame Images (ffi-orig, MAST): Per-CCD-Channel Raw Co-Added Pixel Counts (270 x 6.02 s Frames, 1132x1070 Including Collateral Smear/Black Regions), Native Big-Endian Int32

- Candidate id: `mast_kepler_ffi_orig_raw_counts_i32`
- Width: int32
- Quantity: Raw onboard co-added CCD counts (DN summed over NUM_FRM=270 frames) for each of the 84 Kepler module/output channels. Includes the bias pedestal (~1.9e5), star images up to the multi-million DN co-add saturation level, and the collateral overscan, black and smear columns and rows.
- Source: https://archive.stsci.edu/missions/kepler/ffi/
- Resources: https://archive.stsci.edu/missions/kepler/ffi/, https://archive.stsci.edu/missions/kepler/ffi/kplr2013098115308_ffi-orig.fits, https://archive.stsci.edu/missions/kepler/ffi/kplr2009069022529_ffi-orig.fits
- License: CC0-1.0 (NASA science data license; Kepler is a NASA Discovery mission)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One CCD-channel IMAGE extension (EXTNAME='CHANNEL', 1132x1070 int32) of an ffi-orig file. Each file holds 84 such extensions.
- Estimated samples: 168
- Estimated primary values: 203,000,000
- Estimated download bytes: 815,800,000
- Estimated primary bytes: 814,000,000
- Decode path: Pure stdlib FITS: the primary HDU is a header only (BITPIX 8, NAXIS 0, END inside block 6). Each following IMAGE HDU has a ~4-block header (BITPIX=32, NAXIS1=1132, NAXIS2=1070, no BZERO) followed by 4,845,440 data bytes padded to 2880 bytes. Walk the HDUs, struct.unpack big-endian int32 and write little-endian, one sample per channel. Pin 2 whole ffi-orig files with Content-Length 407,894,400 and sha256 checksums, e.g. kplr2009... (Q1/Q2) and kplr2013098115308 (Q16). Alternatively take a spread of 4 files with a fixed half of the channels via HDU byte-range GETs. The listing shows 155 distinct ffi-orig files.
- Novelty kind: new_source
- Measurement type: raw_space_frame
- Instrument line: Kepler photometer CCD array (42 CCDs / 84 outputs)
- Archive collection: archive.stsci.edu/missions/kepler/ffi
- Novelty evidence: novelty.py --url https://archive.stsci.edu/missions/kepler/ffi/ --terms ffi-orig 'kepler ffi' 'full frame': no Kepler FFI recipe, registry row, ledger row or downstream family. The only Kepler family is the FGS guide-star centroid f64 at 64 bits. The 32-bit raw_space_frame neighbours are mast_tess_spoc_tpf_raw_cnts_i32 (TESS 11x11 time-series stamps, cadence-major) and nasa_sdo_aia_synoptic_i32. This candidate is a full spatial CCD frame from a different instrument, with collateral regions, smear and unremoved cosmic rays.
- Homogeneity: One instrument, one product type (ffi-orig: uncalibrated, 270 co-adds) and one unit (raw DN sum). All 84 channels share the same readout chain and co-add count. Exclude the calibrated ffi-cal (float) files and the K2 FFIs, which have different pointing and thermal regime. Pick whole FFIs so the channel set stays complete.
- Risks: (1) Possible byte-level closeness to the accepted TESS RAW_CNTS int32 family, which is also raw co-added CCD counts with a large bias pedestal. The full-frame spatial layout and collateral regions should separate it, but this is the main rejection risk. (2) Most pixels sit near the 1.9e5-2.5e5 bias-plus-sky level (noise ~1-2k DN), so the low 11-12 bits are noisy. The magnitude still clearly uses the third byte (min 190,206, max 3,218,141 in the probed rows), so the family is not hollow. (3) Each FFI is 408 MB, so only about 2 FFIs fit under the 1 GB cap. Temporal diversity is limited unless channel-subset range GETs are used.
- Probe evidence: 2026-12-16. Listing archive.stsci.edu/missions/kepler/ffi/ shows 155 *_ffi-orig.fits files. HEAD of kplr2009069022529_ffi-orig.fits returned 200 with Content-Length 407,894,400. Range GET 0-31679 of kplr2013098115308_ffi-orig.fits showed primary DATATYPE='ffi', NUM_FFI=270, QUARTER=16, then extension 1 with XTENSION='IMAGE', BITPIX=32, 1132x1070, EXTNAME='CHANNEL', CHANNEL=1, NUM_FRM=270. A range GET of rows 500-503 of channel 1 decoded min 190,206, median 199,419, p99 249,449 and max 3,218,141.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_32bit/scout.20261216_062302_926050.jsonl`).
