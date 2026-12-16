# NIST 2015 Bell-test time-tagger find_sync timetags uint64 development

## Outcome

Accepted `nist_belltest_2015_timetagger_find_sync_timetags_u64`. It contains native little-endian `uint64` event timetags from the custom FPGA time taggers at the Alice (T1) and Bob (T2) stations of the NIST loophole-free Bell test (L. K. Shalm et al., PRL 115, 250402, 2015). There is one sample per find_sync clock-alignment run per station.

This is a new source in the `photon_event_times` measurement type. The type already holds `fermi_gbm_tte_nai_photon_arrival_times_f64` and `mast_hst_cos_fuv_rawtag_photon_time_f32`; this recipe adds the first integer picosecond time-to-digital-converter tick stream. Its structure is a 100 kHz laser-sync lattice with setting and detector edges tens to hundreds of ticks after each sync, plus GPS PPS. Strict v2 measured it STRONG: nearest family `gmn_meteor_trajectory_orbit_summary_f64:beg_julian_date_tdt_f64` at fdist 0.4133, best_bf 8.12 via `zl.delta_int`, gap_pct 0.23.

## Source and rights

- Source: NIST public anonymous S3 bucket `nist-belltestdata`, prefix `belldata/rawdata_from_servers/{alice,bob}/2015_09_1{8,9}/`.
- 77 `*_find_sync.T1|T2.dat.zip` objects, each pinned in `sources.tsv` by key, exact size and MD5. All are single-part, so the MD5 equals the S3 ETag. Total 142,929,407 B.
- Landing page: https://www.nist.gov/pml/applied-physics-division/bell-test-research-software-and-data. Its "rawdata from servers" sub-page links all 85 find_sync zips.
- License: NIST belltestdata DISCLAIMER: "You may use, copy and distribute copies of the software and data in any medium, provided that you keep intact this entire notice. You may improve, modify and create derivative works … and you may copy and distribute such modifications or works." Modified works should carry a dated change notice and acknowledge NIST. The page also says the data was developed by NIST employees and is not subject to US copyright (17 U.S.C. §105).
- The README reproduces the full notice, the NIST attribution, the PRL citation and a dated modification notice. download.sh fails if a fetched page no longer carries the grant sentence.

## Shape and conversion

- Each zip holds one deflated `.dat` member of 24-byte little-endian `<QQQ>` records (channel, timetag, transfer number). The format is confirmed from `bell_server/ttag_stream.py` and `DataProcessingDescription.pdf`.
- Each transfer block is closed by one channel-64 marker record whose second word is a host YYYYMMDDhhmmss wall-clock stamp. Build removes these 171 markers after checking that their transfer numbers and stamps are consistent; the stamps are kept as index metadata.
- Every other record's timetag word is written bit-exact in stored order. There is no sorting, offset removal or split by channel.
- The channel word is emitted as auxiliary `channel_u8` (lossless 0..7). The transfer word is dropped.
- Selection takes all 85 find_sync keys except:
  - 4 empty 198 B stubs;
  - the byte-identical misfiled copy `bob/2015_09_19/01_02_find_sync.T1`;
  - 3 degenerate runs: alice/bob 18_32 (detector-only, about 1k–3k events) and bob 16_21 (sync-only).
- Pockels-cell Bell-trial runs (0.26–2 GB zips, some `.z01` multi-part) are not fetched.

## Accepted output

| Item | Value |
|---|---|
| Primary samples | 77 (38 alice, 39 bob; 2015-09-18: 67, 2015-09-19: 10) |
| Primary values | 31,813,874 |
| Primary bytes | 254,510,992 |
| Median sample | 408,373 values |
| Minimum / maximum sample | 260,757 / 588,555 values |
| Value range | 1,114,406,978,710 to 2,574,158,164,652,096 ticks |
| Bit length of per-sample maxima | 41–52 |
| Auxiliary `channel_u8` | 31,813,874 B |
| Marker records removed | 171 |
| Aggregate primary SHA-256 (sorted sample files) | `bd2d238fa5dbff7bbc7a6022973c3245424d3a9e66e7bc9f00a5be277fb25cfa` |

Per-run channel mix:
- sync (channel 6): 35–50% of events.
- detector (channel 0): 0–30%. Four alice runs (14_17, 14_18, 14_19, 19_15) have 0–9 clicks.
- PPS (channel 5): 0–3 events per run (0: 5 runs, 1: 14, 2: 57, 3: 1).

Two stored irregularities are kept and documented:
- bob 2015_09_18/02_24 has one mid-block counter jump of -414,359,704,911,151 ticks at event 480,059.
- alice 2015_09_18/02_24 has 29,010 equal consecutive timetags (sync and setting on the same tick).

## Judge checks

- `python3 tools/autocollect/gate.py staging/<id>`: PASS, no warnings.
- `bash staging/<id>/verify.sh`: VERIFY OK, run by me (12.6 s). verify.sh is a separate implementation (hand-written ZIP parser, zlib raw inflate with CRC-32, `struct.iter_unpack`) and checks every byte and index statistic.
- My own decode of bob 2015_09_18/02_24 and alice 2015_09_19/02_29 with `zipfile` and `struct` matched the emitted samples byte for byte. Transfer words are 0/1/2 per block, with one marker closing each block.
- Byte inspection of 6 samples:
  - sync deltas 129,102–129,106 ticks;
  - setting offsets 49/62 and 93/107 ticks (Alice) and 351/365 ticks (Bob);
  - PPS events 12,800,025,8xx ticks apart, which confirms the 78.125 ps tick;
  - 7,953–25,745 distinct deltas per sample;
  - no repeated first values across samples, so no near-duplicates.
- The bob 02_24 jump has normal 129,10x sync spacing on both sides. It is a stored tagger artifact, not a concatenation.
- Rights:
  - I read the DISCLAIMER in the downloaded page;
  - I fetched the NIST "rawdata from servers" sub-page and confirmed it links all 85 find_sync keys in this bucket;
  - no restrictive terms appear on the sub-pages;
  - no credentials in any script.
- Novelty: `novelty.py --url` and `--terms` (belltest, timetag, loophole, shalm, find_sync, tdc) match only this staging recipe. `--type photon_event_times` lists GBM TTE f64 and HST COS f32. The instrument line and archive have 0 matches. Strict v2 reports no redundant series, no sibling clones, and no fill or interleave warnings.
- Precedent: the IceCube MJD screen-out concerned a thin catalog timestamp column beside the real measurement columns. Here the timetag is the instrument's only measurement, as in the accepted GBM TTE and HST COS photon-time recipes.
- Documentation nit, not blocking: README/manifest say "~1% to ~30%" detector clicks and "1–3" PPS per run. The realized ranges are 0–30% and 0–3, as recorded above.
