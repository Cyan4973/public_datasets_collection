# TESS SPOC 2-Minute Target Pixel Files: Raw Co-Added Pixel Counts (RAW_CNTS, 11x11 Aperture Stamps per Cadence, before Calibration), Native Big-Endian Int32 FITS

- Candidate id: `mast_tess_spoc_tpf_raw_cnts_i32`
- Width: int32
- Quantity: Raw pixel ADC counts co-added onboard over each 2-min cadence (sums of 2-s CCD frames, including bias and smear), column RAW_CNTS (121J, TDIM 11x11) of the TPF binary table. Probe values 211,411-389,444, all at or above 2^16, so the int32 uses the third byte genuinely.
- Source: https://archive.stsci.edu/missions-and-data/tess
- Resources: https://archive.stsci.edu/missions/tess/download_scripts/sector/tesscurl_sector_40_tp.sh, https://mast.stsci.edu/api/v0.1/Download/file/?uri=mast:TESS/product/tess2021175071901-s0040-0000000008266786-0211-s_tp.fits
- License: CC0-1.0 (NASA science data)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: 'Unless the data file is marked with a restrictive notice or license', data from NASA-led missions 'including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero' ... 'There are no restrictions on the usage of these data.' TESS is a NASA Explorer mission and the FITS headers carry no restrictive notice. The accepted nasa_tess_lightcurves_f32 relies on the same NASA public-data basis.
- Natural record: One target-sector TPF: the full RAW_CNTS column (about 20,309 cadences x 121 pixels = 2.46M int32, 9.8 MB) in cadence order. Pixel-stamp order is kept as stored.
- Estimated samples: 32
- Estimated primary values: 78,000,000
- Estimated download bytes: 1,600,000,000
- Estimated primary bytes: 315,000,000
- Decode path: Pure stdlib FITS: skip the primary HDU and parse the BINTABLE header cards (NAXIS1=2448, NAXIS2 rows, TFORM). For each row, RAW_CNTS sits at byte offset 16 (after TIME D, TIMECORR E, CADENCENO J), 484 bytes = 121 big-endian int32. struct.unpack('>121i'), then emit LE int32. Probe decoded 417 rows from a 1 MB head range.
- Novelty kind: new_quantity
- Measurement type: raw_space_frame
- Instrument line: TESS CCD cameras (SPOC 2-min target pixel stamps)
- Archive collection: MAST (STScI) TESS archive
- Novelty evidence: The only TESS family is nasa_tess_lightcurves_f32: PDCSAP_FLUX from separate *_lc.fits products, a calibrated, detrended 1-D float series. This one uses different files (*_tp.fits) and an uncalibrated raw-count integer pixel-stamp quantity. raw_space_frame exists only at 8/16 bits (IUE, HST, Hinode/IRIS/TRACE i16); the 32-bit raw space detector side has only the AIA synoptic i32 (full-disk solar images). novelty.py --url matches the MAST download path, used by the TESS light-curve and JWST x1dints recipes, which are different products.
- Homogeneity: One camera system (TESS 4 cameras, identical CCDs), one product (SPOC 2-min TPF), one column, one unit (counts per 2-min co-add). Use a single sector or a few sectors and random targets. Optionally restrict to one camera/CCD to tighten the bias regime. Do not mix 20-s fast-cadence TPFs (different co-add depth) or FFI cutouts.
- Risks: (1) Extraction ratio is about 20% (whole 50 MB TPF fetched for about 10 MB RAW_CNTS), but the absolute kept volume is large and there is no column projection. (2) Bias pedestal: values occupy about 18 bits with a constant top byte. That is acceptable but less full-range than ideal. (3) Possible similarity to other int32 count streams (strainmeter, NMR 2rr), though the period-121 stamp structure with PSF peaks is distinctive. (4) Some cadences may carry fill or flagged values. Keep all rows and document them.
- Probe evidence: MAST bulk curl script for sector 40 is live. A 1 MB range of tess2021175071901-s0040-0000000008266786-0211-s_tp.fits gave the BINTABLE header: NAXIS1=2448, NAXIS2=20309, TTYPE4='RAW_CNTS' TFORM4='121J' TDIM4='(11,11)', TUNIT 'count', data start 25920. 417 rows decoded: min 211411, max 389444, 704 distinct values, 100% at or above 65536. Typical row: 211939, 211743, ..., 221489.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_32bit/scout.20261130_094845_706307.jsonl`).
