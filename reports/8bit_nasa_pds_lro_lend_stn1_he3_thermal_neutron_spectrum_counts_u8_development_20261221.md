# LRO LEND STN1 3He thermal-neutron spectrum counts (uint8) development

## Outcome

Accepted `nasa_pds_lro_lend_stn1_he3_thermal_neutron_spectrum_counts_u8` after one repair cycle.

It is the first LEND material in the corpus at any width. Each sample holds the per-second 16-channel pulse-height spectra of STN1, LEND's uncollimated 3He proportional counter, for one complete UTC day in lunar orbit. The only other planetary neutron spectrometry family is `nasa_pds_messenger_ns_event_pulse_heights_u16`, which is per-event phoswich pulse heights from a different mission, a different detector and a different quantity.

The repair in cycle 1 removed a mixed-setting sample. On 20100115, STN1 ran in an alternate instrument setting from 00:00 to 15:47 UTC (hourly ch1 and ch2 about 5 counts/s). January 2010 was re-pinned to 20100116, and a deterministic hourly ch1 rule (> 0.5 counts/s excludes the day) now guards against the same setting in build and verify.

## Source and rights

- Source: NASA PDS Geosciences Node, `LRO-L-LEND-2-EDR-V1.0`, `lro/lro-l-lend-2-edr-v1/lrolen_0xxx/data/YYYY/YYYYMMDD/lend_edr_sci_YYYYMMDD.dat`. Each file is 31,968,000 bytes: 86,400 rows of 370 bytes, sync `7C6EA12C` on every row.
- Pins:
  - per-day `.dat` and `.lbl` MD5s from the collection list `lrolen_0xxx_261214.md5`;
  - size 31,968,000 for every `.dat`;
  - `LEND_EDR_SCI.FMT` SHA-256 `22a27f99d751cc8325c79e75dd1a4725b03a53754c7dfb19a8149efd4740632f`.
- Rights: NASA SMD Science Information Policy. SMD-funded information is to be made publicly available, and "Mission data are released as soon as possible". The volume `aareadme.txt`, `readme.txt` and `errata.txt` state no use restriction. This is the same basis as the accepted LRO Diviner, LRO LOLA and MESSENGER NS recipes on the same host. Access is anonymous HTTPS.

## Shape and conversion

- Natural record: one daily science EDR file. One sample covers all 86,400 rows in stored order × the 16 STN1 channels, seconds-major `[86400, 16]`, 1,382,400 uint8 values.
- Decode: for each row, `>16H` is read at byte offset `r*370+18`, which is `STN1_SPECTRUM` (START_BYTE 19, 16 × MSB uint16), and each value is written unchanged as one byte. Any value above 255 is fatal; none occur.
- Width honesty: the native field is 16-bit, but the counts never exceed 132, so a u16 family would be hollow.
- The build checks the FMT layout, the labels, the file size, the sync on every row and LRO_TIME_SEC continuity.
- Excluded on purpose: SETN, STN2/3, SETN1-4 (different detectors) and SC1-3 (overflows uint8).
- Day-level exclusion rules, re-applied by verify:
  - more than 300 all-zero rows (detector off);
  - any hourly mean ch1 above 0.5 (alternate setting);
  - any hourly rate above 1.5× the day's median hourly rate (SEP onset).
- Selection is pinned in `sources.tsv`: one archived day per month nearest the 15th that passes a 144-row probe, 2009-07 to 2015-03. STN1 reads zero from 2015-04 on, and the errata state that data before 2009-07-03 are unarchived.

## Accepted output

- Pinned days downloaded: 69; 2,205,935,452 bytes on disk, including labels and the FMT file
- Excluded: 1, 20130515 (hourly rate ratio 2.3685, SEP onset after an X1.2 flare)
- Primary samples: 68
- Primary values and bytes: 94,003,200
- Sample size: 1,382,400 values (every sample)
- Value range: 0-132; global zero share 0.3226; mode share per sample at most 0.431; 19-54 distinct values per sample
- Per-day mean rate: 15.99 (20140414) to 37.05 (20100116) counts/s
- Spikes: 1,082 isolated single-channel spike rows with a value ≥ 20, kept as native values
- 20110315: one contiguous 150-row LEND-wide dropout (all-zero rows, 11 PARAMETERS_CHANGED rows), kept under the ≤ 300-row policy
- Strict v2: OK
  - best_bf 3.4504, top op `zl.sparse_num`, production gap -2.02%
  - nearest: `empiar_10511_k2_counting_movie_frames_u8`, fdist 0.262, d_bf 27%, c_top3 30%
  - no redundant, sibling, fill or interleave warnings

## Judge checks

- `gate.py` PASS, no warnings. I re-ran `verify.sh` and it passed (68 verified, 1 excluded, 94,003,200 bytes, max 132).
- An independent `struct` decode of 5 days, every 7th row, against the samples: 0 mismatches. The FMT file confirms the STN1 offset and type.
- Homogeneity scan over all 68 days × 24 h, per-channel shares:
  - `DATA_COLLECTION_TIME` = 1 everywhere;
  - hourly ch1 at most 0.0058;
  - PARAMETERS_CHANGED is non-zero only on 20110315;
  - the ch15 share drifts smoothly (no half-hour step above 0.014);
  - the low/mid channel ratio is a continuum from 0.34 to 0.66.
- The upper tail of that ratio is three kept days with charged-particle background enhancements: SEP decay tails on 20110613 and 20120316, and a small enhancement on 20150315. The excluded SEP onset sits at 1.17. I judged this natural environmental variation of one detector, not a configuration switch. The README could mention these tails, but this does not block acceptance.
- I reproduced the builder's spike statistics exactly (1,082 rows, 6 with a second channel above 10, second-highest channel at most 12).
- All 68 sample SHA-256 are unique; LRO_TIME_SEC is contiguous on every day.
- Novelty: `novelty.py --url` crashes on another recipe's URL, so I did the URL check by grep. No LEND or lrolen recipe, registry row or downstream family exists. The vocabulary and type/instrument/archive queries show only the 16-bit MESSENGER NS family in this measurement type.
- Rights: I fetched the NASA SMD policy page and the LEND volume `aareadme.txt`, `readme.txt` and `errata.txt` myself.
- Minor non-blocking nits:
  - `scripts/discover.py` (author-time only) does not emit the `lbl_md5` column that `sources.tsv` carries;
  - a code comment in `lend_edr.py` still says normal-day ch1 ≤ 0.04, where the manifest correctly says 0.0058.
