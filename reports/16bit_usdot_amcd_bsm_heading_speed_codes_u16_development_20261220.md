# USDOT AMCD J2735 BSM heading and speed codes, uint16: development report

## Outcome

Accepted `usdot_amcd_bsm_heading_speed_codes_u16` after one repair cycle. The first build only collapsed rows with the same `time_received`. That left about 23% multi-RSU relay copies in the series, an amount that depends on roadside-unit (RSU) coverage. The repaired build collapses relay copies on the full Part-I payload within a pinned 50 ms window.

The family carries two primary series of native SAE J2735 V2X Basic Safety Message (BSM) integer codes, vehicle heading and vehicle speed, from the USDOT ITS JPO Advanced Messaging Concept Development (AMCD) connected-vehicle field test. The novelty kind is `new_source`. The corpus already has 16-bit vehicle speed (`openf1_speed`) and i16 CAN signals (comma2k19), but no J2735 or BSM material, locally or downstream.

## Source and rights

- Source: data.transportation.gov (ITS DataHub, Socrata), view `eezi-v4pm`, "Advanced Messaging Concept Development Basic Safety Message". The table has been frozen since 2018-11-09 and has 2,593,113 rows.
- Access: anonymous SODA CSV export, one request per (obu_id, test_no). A live server-side `count(*)` group-by must equal the 60 pinned group counts.
- Licence: CC BY-SA 3.0 Unported.
  - Socrata metadata `license`: "Creative Commons Attribution | Share Alike 3.0 Unported".
  - View JSON: `licenseId` CC_30_BY_SA, termsLink `creativecommons.org/licenses/by-sa/3.0/legalcode`.
  - `download.sh` re-checks both on every run.
  - Attribution: USDOT ITS JPO, DOI 10.21949/1504488. The README carries the share-alike notice.
- Download: 60 CSVs with a 16-column projection, 415,393,681 bytes.

## Shape and conversion

- **Source rows.** Each row is one reception event at the VCC cloud server. `mode_of_transmission` 87-92 is the ID of the forwarding DSRC RSU; there are no cellular rows. `time_sent` is blank and the table has no msgCnt.
- **Relay-copy collapse.** Per record, rows are sorted by `(time_received, :id)`. A row is dropped when an already-kept message with an identical raw 11-field Part-I payload arrived less than 50 ms earlier. Identical payloads 50 ms or more apart are kept.
- **Native double broadcast.** The OBUs update their state at 5 Hz and broadcast each state twice at 10 Hz. Consecutive distinct payloads are 0.20 s apart in vehicle time. These native repeats (about 43% of messages, mostly through the same RSU, about 100 ms apart) are kept and documented.
- **Codes.** heading code = round(deg / 0.0125), 0..28799; speed code = round(m/s / 0.02). The float error must be below 1e-6, and verify adds an exact Decimal remainder check. Output is little-endian uint16, with heading and speed as separate, message-aligned series.
- **Natural record.** One OBU's complete BSM log for one test drive: 10 OBUs x 6 tests = 60 records.
- **Missing and sentinel values.** 0 empty fields. 2 J2735 'unavailable' headings (360) were dropped and counted. Off-lattice values would reject the whole record; none occurred.
- **Degenerate guard.** A record is dropped if it has fewer than 1,000 messages, a mode covering 80% or more of values, or fewer than 64 distinct values. None were dropped.
- **Timing.** No resampling. The irregular ~10 Hz cadence and gaps are kept as received.

## Accepted output

- Source rows: 2,593,113. Relay copies collapsed: 684,442 (26.4%; 7.3-37.7% per record).
- Messages per series: 1,908,669 (16,593..49,973 per record; median ~32,850).
- Primary samples: 120 (60 heading + 60 speed).
- Primary bytes: 7,634,676 (3,817,338 per series).
- Heading: 0..28799, 2,100-5,242 distinct values per record, 42.0% zeros (the OBUs zero heading when stopped).
- Speed: 0..1360 (max 27.2 m/s), 904-1,215 distinct values per record, 42.9% zeros.
- Strict v2: STRONG, with no redundant series, sibling clones, fill warnings or interleave warnings.
  - Heading: best_bf 4.80, nearest fdist 0.675 (CTU-UHB FHR u16).
  - Speed: best_bf 7.13, nearest fdist 0.428 (gamma dose grid u16).

## Judge checks

- `gate.py`: PASS with no warnings. `verify.sh` run by the judge: the self-test passes, and all 60 records are re-derived with byte-identical output and matching per-record counts. `build.sh` reads only local files.
- Relay rule on the raw CSVs: dropped copies at 0-9 ms are 98% different-RSU receptions, so they are genuine relay copies. The ambiguous band at the 50 ms boundary is about 1-3% of messages.
- Native repeats: 42.9% of kept messages repeat the previous payload exactly at about 100 ms, 82% through the same RSU, with 0.6% ABA interleaving. Haversine distance over speed between consecutive distinct payloads is 0.198/0.200/0.202 s (p25/p50/p75). This confirms 5 Hz states broadcast twice at 10 Hz, which is native OBU behaviour, not a pipeline artifact.
- Stationary heading 0: P(h=0 | v=0) = 0.977 and P(h=0 | moving) = 0.002. It is documented and below the 80% fill threshold.
- Bytes decoded with struct: ranges, distinct counts and smooth kinematics are as claimed. Speed fits in 11 bits of the native 13-bit DE_Speed, so u16 is honest and not widened.
- Rights: CC BY-SA 3.0 confirmed in the downloaded metadata_v1.json and view.json for `eezi-v4pm`. The scripts contain no credentials, and positions are never emitted.
- Novelty: `novelty.py` finds no URL, registry or downstream match for J2735, BSM, AMCD or eezi. The label is `new_source`; the card's `new_modality` label is stale.
