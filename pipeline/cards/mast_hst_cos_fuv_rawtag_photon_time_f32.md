# HST Cosmic Origins Spectrograph (COS) FUV Raw Time-Tag Photon Event Lists (rawtag_a/_b, XDL MCP detector): Per-Photon Event Clock TIME on the 32 ms Tick Lattice, Native Big-Endian Float32

- Candidate id: `mast_hst_cos_fuv_rawtag_photon_time_f32`
- Width: float32
- Quantity: Per-photon arrival time since exposure start (s), as the COS flight electronics record it: always a multiple of the 32 ms TIME-TAG tick. The values never decrease and form long runs (many photons share each tick when the target is bright). Run lengths follow the source's Poisson count rate, plus dark counts, stim pulses and changes in the count rate.
- Source: https://archive.stsci.edu/missions-and-data/hst
- Resources: https://mast.stsci.edu/api/v0/invoke, https://mast.stsci.edu/api/v0.1/Download/file?uri=mast:HST/product/lcqz01pzq_rawtag_a.fits, https://mast.stsci.edu/api/v0.1/Download/file?uri=mast:HST/product/lcqz01pzq_rawtag_b.fits, https://archive.stsci.edu/publishing/data-use
- License: Public domain / CC0 (NASA policy, MAST Data Use Policy)
- License evidence: https://archive.stsci.edu/publishing/data-use
- License quote: Most data hosted at MAST are in the public domain. Per NASA policy, they are licensed under CC0 and therefore do not have restrictions on use.
- Natural record: One COS FUV rawtag FITS file, i.e. one exposure on one detector segment (A or B). The sample is the full EVENTS-table TIME column in file order.
- Estimated samples: 150
- Estimated primary values: 67,000,000
- Estimated download bytes: 600,000,000
- Estimated primary bytes: 268,000,000
- Decode path: Pure-stdlib FITS. Walk the 2880-byte header blocks to the EVENTS BINTABLE: NAXIS1=9, TFORM TIME=1E, RAWX=1I, RAWY=1I, PHA=1B. Then slice bytes 0-3 of each 9-byte row as big-endian float32 (struct '>f'). NAXIS2 gives the row count. Emit the column as little-endian f32 with values unchanged. Checks: every value is k*0.032 s within f32 rounding, the column never decreases, and the last value is at most EXPTIME (+1 tick). Pick files with the MAST CAOM API (Mast.Caom.Filtered, instrument_name=COS/FUV, intentType=science, then Mast.Caom.Products filtered to rawtag_a/_b with dataRights=PUBLIC). Pin URI, size and SHA-256.
- Novelty kind: new_quantity
- Measurement type: photon_event_times
- Instrument line: hst_cos_fuv_xdl_timetag
- Archive collection: mast.stsci.edu/hst
- Novelty evidence: novelty.py --url (MAST host) matches only the TESS TPF, TESS light curve and JWST NIRSpec recipes, and none of them uses COS. --terms rawtag/COS/time-tag finds no recipe, registry or downstream family for COS. photon_event_times has a single family, fermi_gbm_tte_nai_photon_arrival_times_f64, which is 64-bit, f64 MET and has no lattice. No 32-bit photon arrival-time family exists. The accepted FUSE TTAG recipe takes only PHA (u8) from different (FUSE) files. Byte check on a 200 kB range probe (17,422 events of lcqz01pzq_rawtag_a): zlib compresses the TIME column 27.7x and xz 32.9x. That is far from the noisy f32 cluster at 1.14-1.38x that keeps getting rejected, so the material is a run-heavy staircase f32, not generic floats.
- Homogeneity: One instrument (COS FUV cross-delay-line MCP), one clock (32 ms TIME-TAG tick), one unit (s since exposure start), one series. Do not mix in NUV MAMA rawtags or corrtag-derived columns. Optionally restrict to the G130M/G160M science gratings. Brightness changes the run length, but the generation process and lattice stay the same. Both segments A and B are allowed as samples of the one series, or segment A only if the builder wants a tighter scope. Use only PUBLIC dataRights (exclusive-access period expired).
- Risks: (1) Strict v2 could pair it with a monotone/staircase f32 timestamp family I could not test locally. The 27x zlib ratio makes a d_bf match against the noisy-float clusters unlikely. (2) Faint targets spread out the runs (dark-dominated, mostly 0-1 events per tick). Prefer exposures with at least about 100k events so the family stays in the run-heavy regime, and record per-file event counts. (3) The MAST download endpoint redirects, so download.sh must use curl -L, and it should verify FITS structure and size because ETags may be absent. (4) Do not use dataRights=EXCLUSIVE_ACCESS products: the listing probe showed both kinds.
- Probe evidence: MAST CAOM API: 23,233 COS/FUV spectrum observations, and 7,314 with t_exptime >= 1500 s. Mast.Caom.Products for obsid 24847129 lists lcqz01pzq_rawtag_a.fits (3,038,400 B) and _b (9,331,200 B), both PUBLIC. For 40 long-exposure observations there are 391 rawtag products totalling 2.16 GB, from 49 kB to 51 MB (median 351 kB). A 200 kB range GET of rawtag_a (curl -L) gave EVENTS NAXIS1=9, NAXIS2=331913, TTYPE TIME/RAWX/RAWY/PHA, TFORM 1E/1I/1I/1B, EXPTIME 400 s. The decoded TIME has 523 distinct values in the first 15,000 events, and every step is 0.0 or 0.032.

Proposed by the autocollect scout on 2026-12-15 (transcript `.data/pipeline/logs/scout_32bit/scout.20261215_220245_982789.jsonl`).
