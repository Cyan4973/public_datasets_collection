# SOFIA FORCAST (Faint Object infraRed CAmera for the SOFIA Telescope) Raw Level-0 Short-Wave-Channel (Si:As BIB, 5-25 um) Chop/Nod Coadder-Buffer Frames, Native Big-Endian Float32 (256x256 x 2 or 4 Planes), One OBJECT Raw FITS File per Sample, Cycles OC1-OC9 (NASA IRSA)

- Candidate id: `irsa_sofia_forcast_raw_swc_chop_coadd_frames_f32`
- Width: float32
- Quantity: Raw mid-infrared detector signal (DN) of the FORCAST SWC 256x256 array. Each plane is one chop/nod coadder buffer (sum over NCOADDS frames divided by the coadd count). The signal is dominated by the telescope and atmosphere background (about 1e3 DN) with hot pixels up to about 1.6e7. In some files the values sit on an exact 1/200 DN averaging lattice.
- Source: https://irsa.ipac.caltech.edu/data/SOFIA/FORCAST/
- Resources: https://irsa.ipac.caltech.edu/data/SOFIA/FORCAST/, https://irsa.ipac.caltech.edu/data/SOFIA/FORCAST/OC8I/20210407_F713/raw/r2/data/si/FT713/B/bFT713_0004.fits, https://irsa.ipac.caltech.edu/data/SOFIA/FORCAST/OC5J/20170803_F426/raw/r4/data/si/FT426/B/bFT426_0039.fits
- License: CC0-1.0 (NASA-led mission data; SOFIA 80/20 NASA/DLR, NASA Ames-operated)
- License evidence: https://science.data.nasa.gov/about/license
- License quote: Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission including observations, engineering, calibration, and auxiliary data are licensed as Creative Commons Zero. There are no restrictions on the usage of these data.
- Natural record: One raw FORCAST FITS file (primary HDU, BITPIX -32, NAXIS 256x256 x NAXIS3 = 2 or 4 chop/nod coadder-buffer planes), in stored plane order. Keep only OBSTYPE='OBJECT' and DETCHAN='SW' (files under the B/ folder).
- Estimated samples: 150
- Estimated primary values: 30,000,000
- Estimated download bytes: 125,000,000
- Estimated primary bytes: 120,000,000
- Decode path: Pure stdlib. Walk the IRSA Apache listings FORCAST/<cycle>/<date_flight>/raw/<rN>/data/si/<FTnnn>/B/. Read each FITS header in 2880-byte blocks (80-char cards: BITPIX, NAXISn, OBSTYPE, DETCHAN, NCOADDS), seek to the data start, struct.unpack('>f'), then repack '<f'. Pick one evenly spaced OBJECT SW file per flight, so the data comes from all 152 flights in 25 cycles. Scan header cards for restrictive or proprietary wording, as the accepted FIFI-LS recipe does.
- Novelty kind: new_source
- Measurement type: raw_space_frame
- Instrument line: SOFIA FORCAST SWC Si:As BIB mid-IR camera (chop/nod coadder)
- Archive collection: irsa_sofia
- Novelty evidence: novelty.py --terms forcast: no matches in recipes, registry, ledger or downstream. The IRSA SOFIA tree is used only by the accepted sofia_hawc_plus_raw_sq1_feedback_i32 (TES bolometer SQUID int32) and irsa_sofia_fifils_raw_red_ramp_readouts_i16 (Ge:Ga ramp int16), which are different instruments, detector physics and dtypes. FORCAST, the mid-IR BIB camera with chop/nod raw float coadds, is absent. Feature probe: NumericFeaturesV2 vectors of two raw files from different cycles, z-scored against the 1,529-entry 32-bit Strict v2 library, give nearest fdist 0.193 (ebsd_euler2_f32) and 0.200 (wmap_qq_weight_f32). Both are above the 0.15 clone threshold but below the 0.40 STRONG threshold.
- Homogeneity: One instrument, one channel (SWC Si:As only; LWC Si:Sb is excluded), one data product (raw OBJECT chop/nod coadds), whole files. 2-plane and 4-plane files hold the same quantity: the plane count follows the sky mode (C2/NMC vs C2NC2). Background level varies with filter and altitude, which is real variation within one regime.
- Risks: (1) The expected verdict is OK, not STRONG: the regime is dense f32 at about 1e3 DN with noisy mantissas, the saturated cluster the user warns about. fdist is 0.19-0.20 on only two probe files, and d_bf/c_top3 were not measured. Rank this candidate below the MEDA one. (2) The 1/200 lattice holds only in some files (OC8I) and depends on NCOADDS. (3) The raw directory layout may differ in early cycles (OC1-OC3), so the builder must discover the layout per flight. (4) Hot or saturated pixels reach about 1.6e7. (5) Each file is only 131k-262k values (above the floor, small natural records).
- Probe evidence: The IRSA listing is live: FORCAST has 25 cycle folders (OC1B-OC9V) holding 152 flight folders in total. OC8I/20210407_F713 B/ has 211 raw files of 546K-1.0M. bFT713_0004.fits header (range GET): BITPIX -32, 256x256x2, INSTMODE C2, DETCHAN SW, NCOADDS 50. Data range-read: plane 0 values 874.4-687,269, 23,192 distinct of 65,536, 100% on a 1/200 lattice. bFT426_0039.fits (OC5J): OBJECT, IMAGING_SWC, C2NC2, 4 planes, NCOADDS 5, values 1,053-3,993,004, 74,740 distinct, no simple lattice. OC5J/F426 B/ lists 438 files. EXES raw was also probed and dropped: int32 values about 1e4, a hollow 16-bit range.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_32bit/scout.20261223_005007_759091.jsonl`).
