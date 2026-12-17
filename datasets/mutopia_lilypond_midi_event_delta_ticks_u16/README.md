# mutopia_lilypond_midi_event_delta_ticks_u16

Per-event **delta times** of the Standard MIDI Files that the LilyPond music
engraver exported for the [Mutopia Project](https://www.mutopiaproject.org/)
free classical-score library, stored as raw **uint16 little-endian**. Each
sample is one MIDI file: a whole piece, or one `\score` block (usually one
movement) of a multi-score piece.

## Material

- Generator: LilyPond's MIDI backend (versions 2.4 to 2.19 in the pinned set).
  It writes SMF format 1 at **384 ticks per quarter note**. Track 0 holds
  tempo, time signature and key; then there is one track per staff or voice.
- Quantity: the variable-length delta-time field that precedes every MTrk
  event (ticks since the previous event of the same track). Values sit on the
  score lattice: 0 for simultaneous events, 96/192/384 for sixteenth, eighth
  and quarter notes, 64/128 for triplets, plus occasional long rests.
- All MTrk chunks are emitted in file order, track 0 included, for every file.
  Its few large values (tempo or time-signature changes, its end-of-track
  event) are part of the native stream. Each track's sequence restarts at its
  own first event.
- Only the delta field is emitted. Pitch, velocity, channel and meta payloads
  are not mixed in.

## Scope and selection (`scripts/discover.py`, authoring time only)

1. Page through the Mutopia catalogue with an empty search
   (`cgibin/make-table.cgi?startat=0..2120`, 213 pages, 2,124 pieces).
2. Pick the MIDI resource per piece deterministically: the
   `-mids.zip` link (one `.mid` per `\score`) when present, otherwise the
   single `.mid`, never both.
3. GET each piece's `.rdf` and require its `<mp:licence>` to equal the
   catalogue licence and to be in the allow-list. Pin its size and SHA-256.
4. HEAD each MIDI resource to pin its exact size. One stale catalogue link
   (piece 665, zip → `.mid`) falls back to the other form in the same
   directory. 4 pieces (1714, 1715, 1829, 1830) have stale links with no
   alternative, and 2 (2207, 2241) have no MIDI link. These 6 are not pinned.

Result: `sources.tsv` lists **2,118 pieces** (1,846 `.mid` and 272 `-mids.zip`),
24,805,770 MIDI bytes plus 2,868,980 RDF bytes. `discovery_summary.json` holds
the discovery counters.

## Licence

Each piece carries its own licence. `legal.html` says: "All music on Mutopia may be freely
downloaded, printed, copied, distributed, modified, performed and recorded ...
All the music is available under Creative Commons licenses which designate
the music as free cultural works." The licence is read from each piece's
`.rdf`. The pinned mix is Public Domain 1,112; CC BY-SA 3.0 470; CC BY-SA 4.0
213; CC BY 3.0 101; CC BY 4.0 81; CC BY-SA 2.5 73; CC BY 2.5 63; CC BY-SA 2.0 5.
Build re-checks the RDF licence and excludes any piece whose string is not
allow-listed. Attribution for the BY and SA licences (sample → Mutopia id,
`mp:id`, licence, composer, title, maintainer, source member and URL) is
written to `index/<id>/attribution.tsv`. `sources.tsv` carries the same data
per piece. Maintainer e-mail and web fields are never copied. Three
`<mp:maintainer>` values are themselves e-mail addresses (pieces 17, 25, 314);
`discover.py` and the pinned `sources.tsv` strip the address (piece 17 keeps
"jeff covey", 25 and 314 are left empty; the Mutopia id, `mp:id` and URL still
identify the credit). Build never writes an e-mail-like string to
`attribution.tsv`, and verify fails if `sources.tsv` or `attribution.tsv`
contains one.

## Record policy (build.sh and verify.sh)

Natural record = one MIDI file: the single `.mid`, or each `.mid` member of the
zip in sorted member-name order. Samples are named `m<id>_00.bin` (single) or
`m<id>_NN.bin` (zip member NN). A record is excluded whole (logged in
`filtered/<id>/decisions.jsonl`, never mixed in) when it is:

- malformed: a bad chunk, a truncated event, a VLQ longer than 4 bytes, an
  undefined status byte, a data byte with no running status, a missing
  End-of-Track, or an MTrk count that differs from the header;
- SMF format 2, or a file whose division is not 384;
- a file with any delta above 65535 (no clamping);
- degenerate (fewer than 2 distinct values);
- a byte-identical duplicate (SHA-256) of an earlier record. Some zips ship
  identical A4 and Letter copies;
- a **redundant part extract**. Orchestral and chamber zips contain the full
  score MIDI and per-instrument part MIDIs whose tracks repeat the score's.
  Within a piece, records are processed by descending header track count, then
  name. A record is dropped when every one of its MTrk tracks is covered by a
  track of a kept record of the same piece. For this comparison only, each
  track is normalized by stripping its leading run of zero deltas, because part
  and score MIDIs carry different tick-0 setup events (part: track name or a
  few control changes; score: program change, track name, instrument name).
  A normalized track is covered when it equals a kept normalized track, or,
  if it has at least 50 events, when a kept normalized track of the same piece
  has a length within max(3, 2%) and
  `difflib.SequenceMatcher(autojunk=False).ratio() >= 0.98` (parts that
  differ by a cue note or two). Emitted samples keep the raw, unstripped
  deltas. Pitch is not compared, so this also drops records whose *timing* is
  a near-copy of a kept record of the same piece: instruments in rhythmic
  unison (e.g. piece 1952 corno II vs corno I, ratio 0.980), reprised numbers
  of an opera (1363: numbers 23, 46, 66 vs 11, 36, 62), a same-rhythm etude
  (929: Sitt etude 9 vs 16, 0.995), and Contrapunctus "rectus" vs its
  inversion "inversus" in 751. In the probe, all 18 part files of BWV 1043
  were exact subsets of its 3 score files.
- a **duplicate delta stream**: different MIDI bytes but the same delta
  sequence as an earlier kept record. Mutopia sometimes catalogues one work
  twice, for example BWV 1013 for flute (1528) and in a sax transposition
  (1527), BWV 1080 Contrapunctus "rectus" as a zip member of 751 and as
  966, or Goldberg variation 28 as 1420 and as member 22 of the guitar
  edition 2203. The stream is hashed over the leading-zero-normalized tracks
  and is registered for kept and redundant-part records alike, so a
  re-catalogued copy of a part already represented is not let back in. The
  first record in id order wins. 4 records were dropped this way;
- a file with fewer than **1,000 events** (`MIN_EVENTS = 1000`).

### Event-count floor (decided in the build phase)

Without an event floor, the realized population was 4,286 records from 1,994
pieces, with a median of **978.5** events. That is below the protocol's
1,000-value median floor, and records are never concatenated. As planned at
authoring time, `MIN_EVENTS = 1000` is therefore applied in
`scripts/mutopia_midi.py`. It excludes 2,643 short records, mostly short
single movements, songs and hymns, and part extracts of short scores. The
kept population is still the full catalogue minus records that fail the
rules: no subset was sampled.

## Realized output (build 2026-12-16)

| quantity | value |
|---|---|
| samples (MIDI files) | 1,911 (850 single `.mid`, 1,061 zip members) |
| pieces | 1,083 |
| values / bytes | 5,675,969 / 11,351,938 |
| events per sample | min 1,000, median 2,020, max 46,398 |
| distinct values (aggregate) | 1,091; zero fraction 51.5% |
| top values | 0, 192, 96, 384, 48, 768, 128, 576 |
| max value | 64,512 |

Exclusions: under 1,000 events 2,643; delta above 65535 279 (162 pieces);
redundant part extract 319; byte-identical duplicate 58; duplicate delta
stream 4; division 480 2. (Repair cycle 1: leading-zero normalization and the
0.98 fuzzy rule moved 184 part records, about 320k values, into "redundant
part extract", mostly in 30 orchestral/chamber pieces such as 245, 248, 250,
273, 274, 385-388, 548 and 1952; the kept set is a strict subset of the
previous 2,096.) In a sample of 60 of the over-65535 files, the
huge deltas were long multi-bar rests inside a track (88), gaps between
tempo or meta events in track 0 (49), and late-entering tracks at their
first event (21).
Licence of the kept samples (pieces): Public Domain 897 (584), CC BY-SA 3.0
369 (264), CC BY 3.0 275 (35), CC BY-SA 4.0 181 (100), CC BY 2.5 77 (18),
CC BY-SA 2.5 59 (39), CC BY 4.0 52 (42), CC BY-SA 2.0 1 (1).

## Parsing

`scripts/mutopia_midi.py` is pure stdlib. `build` uses an offset-walking SMF
parser. `verify` uses a separately written stream parser, re-derives every
decision, and compares every sample byte for byte. Both honour running status,
skip meta (`0xFF type len`) and sysex (`0xF0/0xF7 len`) events by their VLQ
length (both cancel running status), and give `0xC0`/`0xD0` one data byte and
the other channel messages two. Both skip alien chunks. The `selftest`
subcommand runs on synthetic SMFs (running status, meta, sysex, F7 escape,
1-byte messages, delta 65535, alien chunk, error cases, and the decision
rules, including a part that differs from the score only in tick-0 setup
events and a part with one extra cue event, both of which must be dropped as
redundant, plus e-mail stripping) before every build and verify.

## Download

`download.sh` fetches 2 × 2,118 small files in paced batches of 25 URLs per
curl call, with connection reuse and a 1 s pause between batches. It checks
exact sizes, RDF SHA-256, MThd magic and zip integrity, re-fetches invalid
files (up to 5 passes), and writes `downloads/<id>/sha256.lock`. The
`midi_sha256` column of `sources.tsv` (pinned in the build phase from the
first complete download) is enforced too. Expected
size is about 28 MB.

## Known caveats

- Excluding files with any delta above 65535 (no clamping) slightly biases
  the population against orchestral parts with very long rests.
- Material is highly compressible and has low cardinality per file (about 5 to
  40 distinct values, about 50% zeros). That is intrinsic to score-lattice
  timing.
- Near-duplicate editions across *different* pieces are caught only when the
  normalized delta streams are identical; the fuzzy rule is within-piece only.
- Mutopia occasionally re-engraves pieces. A changed file then fails the
  size pin, and `download.sh` stops instead of mixing versions.
