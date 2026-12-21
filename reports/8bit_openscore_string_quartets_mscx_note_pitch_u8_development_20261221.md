# OpenScore String Quartets notated note pitch uint8 development

## Outcome

Accepted `openscore_string_quartets_mscx_note_pitch_u8`. Each sample is one score of the CC0 OpenScore String Quartets corpus: the notated MIDI key number of every note in its four main-score staves.

The quantity is the same as in `maestro_midi_notes` (`midi_note_pitch_u8`) and the downstream `midi_note_pitch_u8`: symbolic MIDI pitch, uint8. The material differs:
- MAESTRO records piano performances, with both hands' note-ons in onset order.
- This recipe records engraved four-part string writing, with each staff's melodic line in stored order. Stepwise motion dominates: |Δ|≤2 for 58.6% of steps, Δ=0 for 17.9%.

This is new content in a known modality, not a new quantity. Strict v2 still measured it STRONG:
- nearest neighbour fdist 0.2268 (`knmi_uurgeg_hourly_visibility_vv_code_u8`, d_bf 0.28, c_top3 0.29);
- MAESTRO is not among the ten nearest families;
- the production model trails the depth-3 OpenZL oracle by 16.5% (best_bf 2.57 vs 2.15).

## Source and rights

- Source: GitHub `OpenScore/StringQuartets` (mirror of musescore.com/openscore-string-quartets), commit `2614b0b2958dd1ce3f52e172a43e5f4d0e29570f`.
- Files are fetched individually from raw.githubusercontent.com. Each is checked against its pinned size and git blob SHA-1 after transport-gzip decode, and SHA-256 values are recorded in `inventory.tsv`.
- Transfer: 145,145,049 stored bytes for 186 files (1,336,646,276 upstream blob bytes; .mscx is gzip-transported).
- License: CC0 1.0. Both of these are pinned by SHA-256 and re-checked by download.sh:
  - LICENSE.txt: "Creative Commons Legal Code / CC0 1.0 Universal".
  - README: "These scores are released under Creative Commons Zero (CC0). See LICENSE.txt."
- Compositions: every kept composer died in 1950 or earlier, so EU life+70 has expired.
- US rule: a score is kept only if its first publication was before 1931. Ten scores are excluded in `rights_exclusions.tsv`:
  - Janáček SQ2: first published 1938.
  - Andrée, Beach Op.89 and Hensel: first published 1978–2002, so protected under 17 USC 303(a).
  - Five Mayer works and one Maier work: manuscript-only.
- Kept on edition evidence:
  - Mayer Op.14: Rob. Timm edition, ca. 1864.
  - Krzyżanowska Op.44: IMSLP "Paris: J. Hamelle, n.d.(1920s?). Plate J. 7266 H.", categorised as first published 1920 and marked Public Domain.

## Shape and conversion

- Natural record: one OpenScore score file, `sq<id>.mscx` or the root `.mscx` inside `sq<id>.mscz`.
- Value: `int(museScore/Score/Staff/Measure/voice/Chord/Note/pitch)`, stored unchanged as uint8.
  - Rests contribute nothing.
  - Grace notes, tie continuations, cue notes and unplayed or invisible noteheads are kept as stored. Together the last three are about 0.1% of notes.
- Excerpts: only the direct `Score/Staff` children are read. 512 nested MS3 linked-part `Score` elements and 232 MS4 `Excerpts/` members are skipped, so excerpt copies are never double-counted.
- Staves are mapped to Part instruments by position. Every sample must be violin, violin, viola, violoncello.
- Three declared auxiliary staves are excluded: two Berg Op.3 "Klang" sounding-pitch staves and one Janáček SQ1 ossia staff, 36 notes in total.
- The four staves are concatenated in stored order and never interleaved.
- Multi-file works (Dvořák B.152 ×12, Mozart K.464 ×4, Mayer Op.14 ×4) stay as the separate files OpenScore stores.

## Accepted output

- Scores in the pinned tree: 196. Excluded for rights: 10. Primary samples: 186.
- Primary values: 1,890,717. Primary bytes: 1,890,717.
- Sample size: minimum 426 values, median 9,409.5, maximum 27,786. p10 2,891, p90 17,737.
- Notes per staff: Violin I 534,843, Violin II 499,446, Viola 471,509, Violoncello 384,919.
- Pitch range 35–107, 70 distinct values; the most common pitch (62, D4) holds 4.96%.
- Program versions: 3.6.2 ×128; 4.4–4.7 ×58.
- Composers: 59.

## Judge checks

- `gate.py` PASS, no warnings.
- `verify.sh` re-run by the judge: 186/186 samples verified byte-equal against an independent iterparse extractor, 0 errors.
- build.sh is local-only and uses only stdlib Python.
- Bytes inspected across all samples with `struct`:
  - value ranges, pitch histogram and interval histogram as listed above;
  - no duplicate sha256, and at most 1.2% shared 24-grams between any two samples;
  - zlib-9 ratio per sample 1.69–4.62.
- Out-of-register notes (42 of 1.89M, 22 ppm) were traced to the source XML. They are cue `<small/>` chords and B1 notes in the Zemlinsky Op.15 cello part, i.e. genuine stored noteheads, not decode errors.
- Note accounting reconciles: 1,890,753 parsed = 1,890,717 emitted + 36 auxiliary.
- Pin list reconciled against the pinned `scores.tsv`: 197 = 186 + 10 excluded + 1 row with no stored file.
- `discover.sh` got a GitHub API 403 on re-run. It is documentation only and not on the build path.
- Rights: LICENSE.txt and README text read from the pinned local copies. Composer death years checked from composers.tsv (maximum 1950). Krzyżanowska Op.44 edition data checked on IMSLP. No credentials in any script.
- Novelty: `novelty.py --terms` (openscore/musescore/mscx/quartet) finds no prior source. `novelty.py --url` crashes on an unrelated recipe URL, so the URL check was done by manual grep.
- Breadth: same measurement_type as `maestro_midi_notes` only. Strict v2 STRONG with no redundant, sibling, fill or interleave flags.
