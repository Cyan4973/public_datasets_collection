# Passive time-bin QKD UQDevices photon time tags uint64 development

## Outcome

Accepted `dataverse_passive_tbqkd_uqd_photon_timetags_u64` after one repair cycle. The repair changed documentation and index stats only; the bytes did not change.

The recipe collects native uint64 detection time tags from the UQDevices FPGA time tagger of a passive time-bin quantum-key-distribution experiment (University of Waterloo). There are two primary series, one per station:
- `bob_timetag_u64`: Bob receiver, 2 detectors plus GPS.
- `alice_timetag_u64`: Alice station, 6-8 detectors plus GPS.

The closest existing family is `nist_belltest_2015_timetagger_find_sync_timetags_u64`, which is also FPGA time-tagger photon timetags but from a different instrument (78.125 ps ticks), a different experiment class (Bell test) and a different archive. Strict v2 does not treat the two as clones (fdist 0.36 for Bob, 0.405 for Alice). This is new content in a known modality.

## Source and rights

- Source: Harvard Dataverse doi:10.7910/DVN/3ODODO, version 2.0 (RELEASED 2025-05-22). The deposit has 27 files (7.42 GB), and 14 of them are `.dat` time-tag files.
- Format, per the dataset README (datafile 6933509, MD5 `200bab2834c833e5c986c09c9f875221`): 9-byte little-endian records. Byte 0 is the channel (uint8); bytes 1-8 are the time tag (uint64, units of 156.25 ps). Channel 11 is a GPS sync at about 1 pps.
- License: CC0 1.0 at dataset level (`rightsIdentifier` CC0-1.0). termsOfUse and termsOfAccess are null, and 0 of 27 files are restricted.
- Pinning: `sources.tsv` pins each of the 14 files by datafile id, directory, name, size and Dataverse MD5. For each Alice prefix it also pins the SHA-256 of a 65,529 B head window and a 65,529 B prefix-tail window.

## Shape and conversion

- One natural record is one time-tagger acquisition file for one station and one run.
- Bob: all 7 files taken whole (5 free-space moving-platform runs, plus 15 m multimode fibre with and without piezo).
- Alice: the 7 upstream files are 0.30-1.47 GB (7.27 GB in total), so each sample is the first 8,000,000 records (bytes 0-71,999,999), fetched by HTTP range. This is a bounded subset under protocol rule 7, labelled as a prefix in the manifest, the README and the index (`is_bounded_prefix`, `byte_range`).
- Conversion: bytes 1-8 of every record are emitted bit-exact as LE uint64 in stored order. There is no offset removal, no sorting, no deltas and no split by channel, and the GPS tags stay in the stream. The channel byte goes out as auxiliary `channel_u8`.
- Source-side defect, kept as stored: nine acquisitions run past 10·2^32 ticks (about 6.71 s): all 7 Bob files and the 2 mmf Alice prefixes. In every one, no detector tag lies in epoch 10, [42,949,672,960, 47,244,640,256) ticks. Those detections are stored +3·2^32 ticks (about 2.01 s) late, under epoch 13.
  - In 6 Bob files they interleave in time order with the genuine epoch-13 tags.
  - In `bob_mmf_15m_piezo` and the two mmf Alice prefixes they form out-of-order blocks. These blocks cause every counted backward step (1, 2 and 2).
  - The descriptive index fields are `detector_tags_epoch10` and `detector_tags_epoch13`.

## Accepted output

| series | samples | values | bytes |
|---|---|---|---|
| `bob_timetag_u64` (primary) | 7 | 15,096,672 | 120,773,376 |
| `alice_timetag_u64` (primary) | 7 | 56,000,000 | 448,000,000 |
| `channel_u8` (auxiliary) | 14 | 71,096,672 | 71,096,672 |

- Primary totals: 14 samples, 71,096,672 values, 568,773,376 bytes.
- Sample size: 302,911 to 8,000,000 values, median 7,970,135.
- Bob extent: 68-105 s (free-space) and 60 s (mmf), reaching 39-40 bits.
- Alice prefix extent: about 5.1 s (free-space, 35 bits), 7.7 s (mmf nopiezo, 36 bits) and 14.6 s (mmf piezo, 37 bits).
- Download: 639,870,048 B of `.dat` data plus about 25 KB of metadata.
- Strict v2: STRONG.
  - Bob: nearest `gmn_meteor_trajectory_orbit_summary_f64` JD at fdist 0.243 (d_bf 0.31), best_bf 3.59, gap -0.33%.
  - Alice: nearest NIST Bell-test timetags at fdist 0.405 (d_bf 0.55), best_bf 4.71, gap -1.38%.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **gate.py:** PASS with no warnings.
- **verify.sh:** I re-ran it; it passes in 10.6 s. It is an independent byte-lane re-derivation with a byte-for-byte comparison and recomputed index stats, including the epoch counts. I also recomputed the SHA-256 of all 28 index rows against the bytes: 0 mismatches.
- **build.sh and scripts:** no network calls (no curl, urllib, socket or http) and no credentials.
- **Rights:** I fetched the Dataverse record live. Latest version is 2.0, RELEASED, license CC0-1.0, 0 of 27 files restricted, and all 14 `.dat` ids, sizes and MD5s match `sources.tsv`.
- **Bytes (inspected with `array('Q')` from /tmp):**
  - 87-99% of values exceed 2^32, so u64 is the honest width, and the low bits use full 1-tick resolution.
  - GPS tags fall at exact multiples of 6.4e9 ticks in all 14 files.
  - First-detector offsets are 0 (Alice free-space) and 828 ticks (Alice mmf).
  - Equal-step counts are 0, 17 and 46 for Bob and 328-866 per Alice prefix.
- **Defect documentation:** every number in the README matches my recomputation from the stored words: the epoch 9-14 table, block positions and lengths (89,117; 14,288 and 685,733; 308,777 records), backstep positions and sizes, and the mmf-nopiezo last tag (49,176,660,748) and max tag (60,129,093,002). A scan of every 2^32 epoch in every sample finds the epoch 10→13 relabelling as the only anomaly.
  - Cosmetic nit: in the mmf Alice prefixes, one epoch-11 record sits between the epoch-10 GPS tag and the relabelled block, so the README's "directly follows" is not exact.
- **Near-duplicates:** the 7 Alice prefixes share 0 five-delta windows pairwise (600k windows each). The Bob runs share at most 5 incidental windows out of 300k. No sample repeats itself.
- **Novelty:** checked with `novelty.py`, through a /tmp wrapper around the known IPv6-URL crash. It found no match for the DOI, instrument or archive. The `photon_event_times` neighbours at 64 bits are NIST Bell test (u64) and Fermi GBM (f64).
