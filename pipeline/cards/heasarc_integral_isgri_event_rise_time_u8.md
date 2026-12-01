# INTEGRAL IBIS/ISGRI Raw Event Lists (HEASARC mirror of ISDC science windows): Native 8-bit CdTe Pulse Rise Time (ISGR-EVTS-ALL RISE_TIME, 0-255) per Event, One Pointing Science Window per Sample, UInt8

- Candidate id: `heasarc_integral_isgri_event_rise_time_u8`
- Width: uint8
- Quantity: Per-photon pulse rise time recorded on board by the ISGRI CdTe pixel electronics (charge-collection time, used for charge-loss/depth correction), FITS column RISE_TIME TFORM 1B, TLMIN 0 TLMAX 255, in stored event order
- Source: https://heasarc.gsfc.nasa.gov/FTP/integral/data/scw/
- Resources: https://heasarc.gsfc.nasa.gov/FTP/integral/data/scw/, https://heasarc.gsfc.nasa.gov/FTP/integral/data/scw/0050/005000210010.001/isgri_events.fits.gz, https://heasarc.gsfc.nasa.gov/FTP/integral/data/scw/0300/030000020040.001/isgri_events.fits.gz, https://heasarc.gsfc.nasa.gov/docs/heasarc/data_policy.html
- License: HEASARC 'Use of HEASARC Data': freely available (only XMM-Newton carries mission-specific non-commercial terms; INTEGRAL not listed). Same evidence basis as accepted heasarc_rosat_pspcb_event_pha_u8.
- License evidence: https://heasarc.gsfc.nasa.gov/docs/heasarc/data_policy.html
- License quote: HEASARC materials are all available freely for your use.
- Natural record: One INTEGRAL pointing science window (ScW id ending in 0, ~0.5-1 h): the complete ISGR-EVTS-ALL binary table of isgri_events.fits.gz (~1.5 M events in the probed ScW); sample = RISE_TIME column of all rows in stored order.
- Estimated samples: 60
- Estimated primary values: 90,000,000
- Estimated download bytes: 1,800,000,000
- Estimated primary bytes: 90,000,000
- Decode path: Pure stdlib: gzip.open, walk 2880-byte FITS HDUs (primary, ISGR-EVTS-PRW, ISGR-EVTS-SRW, ISGR-EVTS-ALL), compute column offsets from TTYPEn/TFORMn (NAXIS1=30: DELTA_TIME B@0, RISE_TIME B@1, ISGRI_PHA I@2, ISGRI_Y B@4, ISGRI_Z B@5, DETY B@6, DETZ B@7, OB_TIME 4I@8, ISGRI_PI B@16, ISGRI_ENERGY E@17, SELECT_FLAG B@21, TIME D@22), emit byte 1 of each row. Do not assume offsets; verify against header.
- Novelty kind: new_source
- Measurement type: detector_pulse_rise_time
- Instrument line: INTEGRAL IBIS/ISGRI CdTe pixel detector layer
- Archive collection: heasarc_integral_scw
- Novelty evidence: novelty.py --url https://heasarc.gsfc.nasa.gov/FTP/integral/data/scw/ --terms INTEGRAL ISGRI 'rise time': same host only (ROSAT PSPC PHA u8, NICER detector u8 / PI i16, Fermi LAT f32, SDO AIA i32). No INTEGRAL mission, no ISGRI, and no rise-time or pulse-shape quantity anywhere in datasets, staging, registry, ledger or downstream. --type detector_pulse_rise_time and --archive heasarc_integral return 0. Pulse rise time is a different physical quantity from the accepted pulse-height families (ROSAT PSPC, FUSE MCP).
- Homogeneity: One instrument (IBIS/ISGRI CdTe layer), one column, one event-list format. Restrict to pointing ScWs (type 0) inside one early-mission epoch, e.g. revolutions 0050-0400 (2003-2006), stratified evenly across revolutions, because ISGRI gain and rise-time behaviour drift over the mission. Exclude slews, ScWs with fewer than about 100k events, and ScWs with IBIS in non-standard modes. Never mix in ISGRI_PHA (11-bit), ISGRI_PI or coordinates.
- Risks: Breadth: RISE_TIME is an independent-per-event 8-bit draw from a skewed distribution (mode about 17, tail to 127, H0 6.42, lzma 0.82). That is the shape that has sometimes come out zlsim WEAK against noise-like u8 families, though the accepted ROSAT and FUSE PHA event streams passed. Rights: INTEGRAL is an ESA mission, and the only evidence is HEASARC's blanket 'freely available' statement, so the screener may want ESA/ISDC confirmation. Poor extraction ratio: about 1 byte kept per 20 downloaded, because each event row is 30 bytes and the files are gzipped. Mitigate by taking whole files but limiting the ScW count. DELTA_TIME looked uniform 0-255 (a timing counter) and ISGRI_PI was constant in the probe, so neither should be emitted.
- Probe evidence: HEASARC scw/ directory listing is live: 2,894 revolution dirs, about 100-240 ScWs each. 1-byte range GET on 0300/030000020040.001/isgri_events.fits.gz returned 206. A 2 MB range of 0050/005000210010.001/isgri_events.fits.gz (29 MB total) gunzipped to 3.19 MB and showed: ISGR-EVTS-ALL NAXIS1=30, NAXIS2=1,536,934, RISE_TIME TFORM 1B with TLMIN 0 and TLMAX 255. Decoding 90,410 rows gave RISE_TIME min 6, max 127, 122 distinct values, top codes 17/16/18/19 at about 2.9% each, H0 6.42, lzma 0.819.

Proposed by the autocollect scout on 2026-11-30 (transcript `.data/pipeline/logs/scout_8bit/scout.20261130_173708_378796.jsonl`).
