# Event-Based Polymer Microsphere Flow: Prophesee event-timestamp uint32 development

## Outcome

Accepted `dataverse_microsphere_prophesee_event_timestamps_u32`.

**What it holds.** The raw per-event timestamps (`t`, integer microseconds) of a 1280x720 event camera. The camera sits on a custom neuromorphic microscope imaging 4 µm polystyrene microspheres in microfluidic flow. The source is the *Event-Based Polymer Microsphere Flow Dataset* (Cui, Chen, Zhang, Hou, Zhong, Wang 2026).

**Novelty.** This is the first event-camera timestamp family at 32 bits.
- The modality already exists at 64 bits as `hf_edged_uslam_davis346_event_timestamps_u64`: a different sensor (DAVIS346) and source, with ns epoch time.
- `tumvie_prophesee_gen4_events_xy_u16` holds pixel addresses only.
- Novelty is therefore labelled `new_content_same_modality`, although the source and instrument are new to the corpus and to the downstream mirror.

## Source and rights

**Source.** Harvard Dataverse doi:10.7910/DVN/4DTC8B, dataset version 2.0, released 2026-10-13T18:43:20Z. It holds 182 recordings in 80.5 GB of zips.

**Selection.** All 16 zips of `4um/10x_low` (datafiles 14324603..14324683), pinned in `selection.tsv`:
- per zip: id, size, Dataverse md5 and central-directory sha256;
- per CSV member: local-header offset, slice length, compressed and uncompressed size, CRC32 and flags.

**License.** CC BY 4.0, declared in the version-pinned dataset JSON as `{"name": "CC BY 4.0", "uri": "http://creativecommons.org/licenses/by/4.0"}`.
- `termsOfUse`, `termsOfAccess` and `guestbookId` are null.
- All 17 objects in the condition folder have `restricted=false`.
- `check-meta` re-checks the license, version state and per-file pins on every download and build.

**Access.** Anonymous `/api/access/datafile/<id>` answers 303 with a signed S3 URL that honours Range; the URL is re-resolved for every range.

**Attribution.** The manifest cites the six authors and the DOI.

## Shape and conversion

**Natural record.** One event-camera recording: the full `t` column of `N.csv` inside `N.zip`, in file order. No windowing or sharding.

**Download.** Range GETs only:
- each zip's central directory plus EOCD, 5,059 B in total;
- each `N.csv` deflate member, 949,851,521 B in total.

The AVI members (about 1.4 GB) are never fetched.

**Decode.** Pure stdlib.
1. Check the local header against the central directory.
2. Inflate the raw deflate stream; exact length and CRC32 are checked.
3. Validate every headerless `x,y,p,t` row strictly: only `[0-9,\n]`, exactly 4 fields, x<1280, y<720, p∈{0,1}, t<2^32 and non-decreasing.
4. Write `t` verbatim as little-endian uint32.

No rebase, delta coding or scaling is applied. x, y and p are not emitted.

**Scope exclusions.**
- `4um/10x_mid` and `4um/10x_high` are a different regime: about 10 M events/s, about 90% zero deltas, sub-second recordings, and t below about 2^20.
- All 20x/40x and 10 µm conditions are other optical regimes.

## Accepted output

| Measure | Value |
|---|---|
| Series | `event_t_us_u32`: uint32, little-endian, `native_numeric`, `natural_record_kind = event_camera_recording` |
| Samples | 16 (recordings 1..16) |
| Primary values | 164,752,467 |
| Primary bytes | 659,009,868 |
| Events per sample | min 10,079,862, median 10,281,280.5, max 10,432,378 |
| t_max per recording | 166,066,019 to 230,827,891 µs (2.8 to 3.8 min; top byte 0x09 to 0x0D) |
| Zero deltas per recording | 234,058 to 312,358 (2.3 to 3.1%) |
| Mean delta | 16.5 to 22.5 µs |
| Max delta | 317 to 393 µs |
| Strict v2 | OK |

Strict v2 details:
- best_bf 5.42 (`zl.delta_int`), gap_pct -0.08;
- nearest family `empiar_13527_falcon4i_eer_electron_event_index_u32` at fdist 0.2527, d_bf 0.163;
- no redundant, sibling, fill or interleave flags.

**Identical event counts.** Several recordings share an exact count: 10,079,862 for #1, #2 and #16; 10,432,373 for #4 to #9; 10,281,279 for #11 to #14. This is most likely a recorder or export cap. The recordings are distinct material (see Judge checks).

## Judge checks

**Mechanics.** `python3 tools/autocollect/gate.py staging/<id>`: PASS with no warnings.

**Reproducibility.** I re-ran `bash staging/<id>/verify.sh` myself: exit 0 in 83 s.
- It re-checks the central directories, re-inflates all 16 members and re-parses every row with an independent parser.
- It compares all 164,752,467 stored words and re-derives the index, stats and manifest totals.
- `build.sh` makes no network calls.

**Bytes.** Stdlib `array('I')` over all 16 samples.
- Values are strictly non-decreasing.
- Delta histograms are roughly geometric. The most common delta is 1, and zero deltas occur at about half that frequency, as expected from integer flooring of a ~50 kHz Poisson-like process.
- Delta entropy is 5.52 to 5.95 bits. Parity is 0.50, so there is no tick lattice.
- Event rate per 1-s bin: p5 about 41 to 46 k/s (background floor), max 60 to 89 k/s (particle bursts).
- Raw CSV head rows show real x,y,p values with hot pixels recurring across recordings, a real-sensor signature.

**Copy check.** The recordings with identical counts are not copies or overlapping segments:
- they have different first-row pixel sequences and different t_max;
- across all 120 pairs, 0 delta 8-mers are shared at content-defined anchors (gaps ≥180 µs; 513 to 4,392 anchors per recording);
- an independent brute-force scan of sampled 12-delta windows against every other recording's full delta stream also found 0 cross hits.

**Rights.** I read the downloaded `dataset_v2.0.json` myself and confirmed the license, the null terms and guestbook, and `restricted=false` for the selected files. There are no credentials in any script and no personal data.

**Novelty.**
- 4DTC8B and "microsphere" are absent from `datasets/`, the registry and `transformer/source_data`; the only hit is the ledger row for this candidate.
- `novelty.py --url` crashes on every URL ("Invalid IPv6 URL", a tool bug), so I grepped manually instead.
- `novelty.py --type event_camera_timestamps` shows only the 64-bit DAVIS346 family.

**Documentation nit.** The README and the builder summary state the max delta as "229-369 µs"; the index gives 317 to 393 µs. This is cosmetic and does not affect any claim used for acceptance.
