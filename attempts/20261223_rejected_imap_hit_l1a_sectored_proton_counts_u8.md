# imap_hit_l1a_sectored_proton_counts_u8

- Date: 2026-12-23
- Status: rejected
- Candidate dataset: IMAP HIT L1A counts-sectored, h_sectored_counts [1440 x 3 x 15 x 8] (CDF_INT8 container). Keep only the non-fill H minutes (432 blocks of 120 values per day) and store them as uint8, one sample per daily CDF, all 166 days 2026-05-19..2026-10-31.
- Source: https://api.imap-mission.com/query?instrument=hit&data_level=l1a&descriptor=counts-sectored (240 released rows, 166 days, highest minor version v001.0002..0008; /download/<file_path> redirects with a 302 to a presigned S3 URL). License: NASA SMD CC0 for NASA-led missions (https://science.data.nasa.gov/about/license); the in-file Rules_of_use is the same as in the accepted IMAP recipes.
- Why it looked promising: a new instrument (HIT) with a 2-D angular sector structure, uncompressed Poisson counts, and quiet and SEP regimes of one process. The scout reported a maximum of 56 over 9 probe days and said values never exceed 255.
- Failure class: width infeasible / not native width (the count domain exceeds uint8 on SEP days).
- What happened: I parsed 8 daily files with the repository's pure-stdlib CDF reader (cdf3.py). The structure matched the card in every file: 1,440 records, exactly 432 valid H blocks, no partly filled blocks, and each block equal to the raw sectorates row for minute%10 = energy range. The maximum H count per sector-minute was:
  - 20260924: 2 (99.0% zeros)
  - 20260519: 4 (91.2% zeros)
  - 20261031: 7 (64.2% zeros)
  - 20261030: 17 (40.4% zeros)
  - 20261012: 100
  - 20260605: 178
  - 20260526: 405
  - 20260803: 730
  - 20260801: 4,543 (dynamic-threshold state 1 on 1,265 of 1,440 minutes)

  File size tracks count level. The pinned listing has 14 days at 700 KB or more (the 787 KB, 815 KB and 1.24 MB files all overflow), so about 8–12% of days, all of them SEP peaks, exceed 255. Onboard, the sectored rates are 16-bit telemetry words (imap_processing hit/l0/constants.py: sectorates HITPacking(16, 1920, (8, 15)); decompress_rates_16_to_32 with a 12-bit mantissa and 4-bit exponent, identity up to 8191). So the native width is 16 bits.
- Evidence: probe files and scripts are in /tmp/autocollect/imap_hit_l1a_sectored_proton_counts_u8/ (dl/, work/probe2.py, discover/headers.tsv). The pinned all-day listing is staging/imap_hit_l1a_sectored_proton_counts_u8/sources.tsv (166 rows; SHA-256 cc5bba866ec793c18d63be8f320927d9f4181efccd1d647625a0e49ff7440a0c), together with discover.sh, scripts/discover.py and scripts/cdf3.py, left in staging as a starting point for a retry.
- Logs: /tmp/autocollect/imap_hit_l1a_sectored_proton_counts_u8/discover.log
- Decision: rejected as uint8. Storing these counts as u8 is only possible by dropping the SEP-peak days because of storage width. That censors the high-intensity regime and leaves a quiet-only sparse family, which is weaker and more likely to clone LEND, DAN or GLOWS low-count u8 families. It also conflicts with width honesty, since the native telemetry width is 16 bits.
- Retry conditions: re-scout as a 16-bit candidate (e.g. imap_hit_l1a_sectored_proton_counts_u16) that keeps all 166+ days unchanged as uint16. The scout must decide explicitly how to treat dynamic-threshold state 1 minutes (2026-08-01) and must accept that quiet days use only the low byte. The download is about 57 MB; sources.tsv and the discovery scripts are already in staging.
