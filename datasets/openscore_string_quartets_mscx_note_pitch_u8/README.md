# OpenScore String Quartets: notated note pitch (uint8)

`openscore_string_quartets_mscx_note_pitch_u8` collects, for each CC0
[OpenScore String Quartets](https://github.com/OpenScore/StringQuartets) score,
the notated MIDI key number (`<Note><pitch>`, 0-127, 60 = middle C) of every
note in the four main-score staves. Values run staff by staff in stored order
(Violin I, Violin II, Viola, Violoncello), and within a staff in measure, voice
and chord-note order. There is one uint8 sample per score file.

## Source and pinning

- Repository: `OpenScore/StringQuartets`, commit
  `2614b0b2958dd1ce3f52e172a43e5f4d0e29570f`. It mirrors
  musescore.com/openscore-string-quartets: 197 catalogue rows and 196 stored
  score files by 64 composers, mostly from the long 19th century.
- `scores_pinned.tsv` lists the 186 kept files with their repository path,
  size, git blob SHA-1, MuseScore version and IMSLP source-file id.
  `discover.sh` / `scripts/discover.py` regenerate it from the GitHub tree API
  at the commit. The list comes from the tree rather than `data/scores.tsv`
  because the catalogue has one row with no stored file (32239823, a duplicate
  of Mozart K.168). Some directories also hold several score files: Dvořák
  B.152 has 12, and Mozart K.464 and Mayer Op.14 have 4 each.
- `download.sh` fetches each file from `raw.githubusercontent.com` at the
  commit:
  - `.mscx` (MuseScore 3.x XML, 2-26 MB each) is fetched with
    `Accept-Encoding: gzip` and stored gzip-compressed, about 33x smaller.
  - `.mscz` is stored as-is.

  Every file is checked against its size and git blob SHA-1 after decoding,
  and its main score must be museScore XML. Per-file SHA-256 values of the
  stored and decoded bytes go to `downloads/<id>/inventory.tsv`.
  `LICENSE.txt`, `README.md`, `data/scores.tsv` and `data/composers.tsv` are
  pinned by SHA-256, and the CC0 text is re-checked. The 612 MB codeload
  zipball, which bundles PDFs and .mxl files, is deliberately not used.
- Expected transfer and disk use: about 155 MB.

## Rights

- Transcriptions: CC0 1.0 (LICENSE.txt). The README says "These scores are
  released under Creative Commons Zero (CC0)" and asks, without requiring it,
  that OpenScore String Quartets be credited.
- Compositions: every composer died in 1950 or earlier, so EU life+70 terms
  have expired. For the US, a score is kept only if IMSLP documents first
  publication before 1931. `rights_exclusions.tsv` lists the 10 dropped scores
  and the reason for each:
  - Janáček SQ2: first published 1938.
  - Andrée (2000), Beach Op.89 (1994) and Hensel (1988): first published
    1978-2002 after the composers' deaths, so protected under 17 USC 303(a)
    until at least 2047.
  - Five Emilie Mayer quartets and Amanda Maier's quartet: manuscript-only
    works whose first-publication date is undocumented.

  The IMSLP check covered the 20th-century works and every work that IMSLP
  lists from a manuscript or that has no first-publication field. Late works
  that pass include Bartók SQ1 (1911) and SQ2 (1920), Berg Op.3 (1921), Fauré
  Op.121 (1925), Schulhoff SQ1 (1925), Zemlinsky Op.19 (1925), Janáček SQ1
  (1925), Cras (1926), Delius (1922), Koechlin Op.51 (1921) and Moeran (1923).
  Mayer Op.14 has no IMSLP first-publication field, but its IMSLP page has a
  scan of the parts as first published: "Berlin: Rob. Timm et C., n.d.
  (ca.1864?). Plate R.T. et C. 90", with the 1864 date estimated from Brand,
  *Komponistinnen in Berlin*. It is kept on that 19th-century edition. Krzyżanowska Op.44 is kept on IMSLP's "1920s?" Hamelle edition.

## Decode

- `.mscx` holds the whole score. For `.mscz` (zip), only the single root-level
  `.mscx` is read, cross-checked against the first `.mscx` rootfile in
  `META-INF/container.xml`. `Excerpts/*.mscx` part files are ignored.
- MuseScore 3 files embed every linked part again as nested `museScore/Score/Score`
  elements. Only the direct `museScore/Score/Staff` children are read, so each
  note counts once; in the probe file the raw `<pitch>` tag count is twice the
  real note count.
- Build path (ElementTree tree walk): `Staff/Measure/voice/Chord/Note/pitch`.
  Rests and other voice elements (dynamics, spanners, tuplet markers) are skipped.
- Score/Staff elements are mapped to Part instruments by position (MuseScore
  4.6+ omits the `id` attribute on `Part/Staff`). After removing declared
  auxiliary staves, each score must have exactly 4 staves with instruments
  violin, violin, viola, violoncello, in that order. Pitches outside 0-127 and
  Notes without a `<pitch>` are fatal.
- Auxiliary (non-performer) staves, listed in `AUX_STAVES` in
  `scripts/oss_pitch.py` by position and part name and limited to 50 notes each,
  are excluded. Only 2 of the 186 scores have them, 36 notes in total: Berg Op.3
  (sq8955300) has two "Klang" staves that give the sounding pitch of harmonic
  passages (15 + 18 notes), and Janáček SQ1 (sq7158117) has an unnamed fifth
  violoncello ossia staff (3 notes in m. 5).
- Verify path (independent `iterparse` with an element stack): every `<pitch>`
  whose parent is `<Note>` and whose ancestry starts with
  `museScore/Score/Staff`. Sample bytes must match exactly.
- `scripts/oss_pitch.py selftest` builds synthetic MS3 files with inline
  excerpts and MS4 zips with `Excerpts/` members, including tuplets, grace
  chords and rests. It also checks that out-of-range pitches and 5-staff
  scores are rejected. The self-test runs in download, build and verify.

## Output

- `samples/<id>/score_note_pitch_u8/sq<score_id>.bin`: raw uint8, one value per
  note.
- `index/<id>/samples.jsonl`: the standard fields plus `score_id`,
  `source_path`, `source_git_blob_sha1`, `musescore_program_version`,
  `staff_instruments`, `staff_note_counts`, `min`, `max` and `sha256`.
- `filtered/<id>/build_stats.json`: totals, the pitch histogram and structure
  counters (skipped nested scores, ignored excerpt members, measures, chords,
  rests).

## Expected material

Realized: 186 samples, 1,890,717 uint8 values (= bytes), median 9,409.5 notes
per score, min 426, max 27,786. 70 distinct pitches, range 35-107. Notes per
staff position overall: Violin I 534,843, Violin II 499,446, Viola 471,509,
Violoncello 384,919. Files: 128 written by MuseScore 3.6.2 and 58 by 4.4-4.7.
The skipped structures were 512 nested MS3 excerpt scores and 232 MS4
`Excerpts/` members. Most consecutive steps
within a staff are 0-2 semitones of stepwise melodic motion, with occasional
leaps, double stops and chords.

Breadth keys: `measurement_type = midi_note_events` (the same kind of quantity
as `maestro_midi_notes`, which holds piano performance MIDI in onset order),
`instrument_line = openscore_musescore_string_quartet_engraved_scores`,
`archive_collection = github.com/OpenScore/StringQuartets`.

## Run

```bash
bash staging/openscore_string_quartets_mscx_note_pitch_u8/download.sh
bash staging/openscore_string_quartets_mscx_note_pitch_u8/build.sh
bash staging/openscore_string_quartets_mscx_note_pitch_u8/verify.sh
```

All scripts honour `DATA_DIR` (default `.data`) and log to
`$DATA_DIR/logs/openscore_string_quartets_mscx_note_pitch_u8/`.
