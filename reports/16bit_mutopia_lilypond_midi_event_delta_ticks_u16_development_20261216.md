# Mutopia LilyPond MIDI event delta-time uint16 development

## Outcome

Accepted `mutopia_lilypond_midi_event_delta_ticks_u16` after one repair cycle.

The recipe collects the Standard MIDI File delta-time field: the native variable-length tick count before every MTrk event. The files are the MIDI exports that LilyPond produced for the Mutopia Project's free classical scores, all at 384 ticks per quarter note. The corpus already holds MIDI material, but only MAESTRO performance pitch and velocity at 8 bits (`maestro_midi_notes`, downstream `midi_note_pitch_u8` and `midi_note_velocity_u8`). Score-lattice timing at 16 bits is a new quantity from a new source.

Repair cycle 1 fixed two defects:
- **Near-duplicate part extracts.** Part MIDIs differed from score tracks only in their tick-0 setup events, so exact matching missed them. The rule now strips leading zero deltas and adds a within-piece `SequenceMatcher` match at ratio 0.98 with a length tolerance of max(3, 2%). This dropped 184 more part records, and the stream hash caught one more duplicate stream.
- **E-mail addresses.** They were removed from the committed `sources.tsv`. Build and verify now enforce their absence.

## Source and rights

- Source: official Mutopia Project tree `https://www.mutopiaproject.org/ftp/<Composer>/<Work>/<Piece>/`, discovered from the catalogue (`make-table.cgi`, 213 pages, 2,124 pieces).
- Pinned: 2,118 pieces. Each piece has one `.rdf` (size and SHA-256 pinned) and one MIDI resource: 1,846 single `.mid` and 272 `-mids.zip`, size and SHA-256 pinned. Together that is 24,805,770 MIDI bytes plus 2,868,980 RDF bytes. Six pieces are not pinned: four have stale links and no alternative, two have no MIDI.
- Licence: `legal.html` says "All music on Mutopia may be freely downloaded, printed, copied, distributed, modified, performed and recorded … available under Creative Commons licenses which designate the music as free cultural works" (CC BY-SA 1.0–4.0, CC BY 2.5–4.0, Public Domain).
- Per-piece licence comes from `<mp:licence>` in the `.rdf`. All 2,118 values are on the allow-list: PD 1,112, BY-SA 3.0 470, BY-SA 4.0 213, BY 3.0 101, BY 4.0 81, BY-SA 2.5 73, BY 2.5 63, BY-SA 2.0 5.
- Attribution (sample, Mutopia id, mp:id, licence, composer, title, maintainer, member, URL) is written to `index/<id>/attribution.tsv`. Maintainer e-mail and web fields are never copied.

## Shape and conversion

- **Natural record:** one LilyPond MIDI file, either the single `.mid` or each `.mid` member of the per-`\score` zip.
- **Decoding:** each sample holds the VLQ delta of every event in every MTrk chunk, in file order, track 0 included. Decoding honours running status, skips meta and sysex events by their VLQ length, and reads one data byte for C0/D0 messages. Values are written raw as uint16 little-endian.
- **Exclusions:** whole records are excluded, never clamped or truncated, when they hit any of these rules:
  - a malformed SMF;
  - format 2;
  - a division other than 384;
  - any delta above 65535;
  - fewer than 1,000 events;
  - fewer than 2 distinct values;
  - a byte-identical duplicate;
  - a duplicate of an earlier record's normalized delta stream;
  - a redundant part extract (every normalized track exactly or ≥0.98-similarly covered by a kept record of the same piece; full scores are processed first).
- **Leading-zero normalization** is used only for these comparisons. The emitted samples keep the raw deltas.
- **Parsers:** build and verify use independently written SMF parsers.

## Accepted output

| quantity | value |
|---|---|
| pieces pinned / with kept samples | 2,118 / 1,083 |
| primary samples | 1,911 (850 single `.mid`, 1,061 zip members) |
| primary values | 5,675,969 |
| primary bytes | 11,351,938 |
| sample size | min 1,000, median 2,020, max 46,398 values |
| distinct values (aggregate) | 1,091; zero share 51.5% |
| top values | 0, 192, 96, 384, 768, 48, 128, 576 |
| max value | 64,512 |
| aggregate SHA-256 | `dca31dd0fabcd3171b78d64cacd0805217ffa2f448f5339162deebc5c0ebb940` |

Exclusions:

| rule | records |
|---|---|
| under 1,000 events | 2,643 |
| any delta above 65535 | 279 |
| redundant part extract | 319 |
| byte-identical duplicate | 58 |
| duplicate delta stream | 4 |
| division 480 | 2 |

The unfiltered median was 978.5 events. The 1,000-event exclusion follows the Pfam <50-position precedent and is documented in the README.

## Judge checks

- **Mechanics:** `gate.py` PASS with no warnings.
- **Reproducibility:** I ran `verify.sh` myself: selftest OK, verify OK, manifest counts match, and the aggregate hash equals `build_summary.json`. `build.sh` and `mutopia_midi.py` contain no network calls.
- **Byte check:** a third SMF parser I wrote matched 120 random samples (seeds 7 and 123) byte for byte against the pinned `.mid` and zip members. All are at division 384.
- **Distributions:**
  - Per-sample distinct values range from 3 to 132 (median 16), zero share from 9% to 84% (median 50%), and max delta has a median of 5,376 (p90 33,792). The high byte is genuinely used, so the width is honest.
  - Track 0 is a median 0.3% of each sample.
  - The LilyPond 2.4–2.19 version groups share the same top values.
- **Off-lattice values:**
  - About 55 samples have more than 10% off-16-grid values. They come from LilyPond's `articulate` script, which gives 7/8 note splits (336+48, 84+12).
  - 122 samples have more than 1% delta=1 values. They come from 2.10/2.12 exports that end a note one tick early (127/1).
  - Both are native output of the same backend at the same tick unit, not a separate regime.
- **Repair verification:**
  - The leading-zero and fuzzy rules, the stream hash over normalized tracks, and the new selftests are in `scripts/mutopia_midi.py`.
  - Exclusions moved from 135 to 319 redundant parts and from 3 to 4 duplicate streams.
  - My e-mail regex finds 0 matches in `sources.tsv` and `attribution.tsv`.
- **Residual near-duplicates:** a MinHash (12-grams) plus `SequenceMatcher` scan over all 1,911 samples finds 12 pairs at ratio ≥ 0.95 and 19 at ≥ 0.9. Most are cross-piece re-editions: Goldberg variations 1408–1418 vs guitar-ensemble 2203, transposed BWV 1012 (1503/1504 vs 2224), and Widmung 588 vs its low-voice edition 2210. That is under 1% of values, disclosed in the README caveats, and not material.
- **Rights:** I read the downloaded `legal.html` and checked all 2,118 RDF licences against the allow-list. The scripts contain no credentials.
- **Novelty:**
  - `novelty.py` was run through a wrapper that skips a malformed corpus URL. It finds only this recipe for the Mutopia URL and the mutopia/lilypond terms.
  - Type, instrument and archive matches are 0/0/0.
  - The `midi` term hits are humidity substrings, apart from MAESTRO u8.
- **Breadth:** Strict v2 rates it STRONG.
  - Nearest neighbour: `covertype_uci:cov_col_04`, fdist 0.616.
  - Gap -10.12%, best_bf 12.57, top op `divide_by_gcd`.
  - The lag-2 interleave advisory is note-off/note-on alternation within the single native delta field. De-interleaving by event type would be an arbitrary remap, so it is a false positive.
