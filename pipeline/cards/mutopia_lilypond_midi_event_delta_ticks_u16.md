# Mutopia Project (Public Domain / CC BY / CC BY-SA per piece): LilyPond-Engraved Classical Scores Exported as Standard MIDI Files, Per-Event Delta Times in Ticks at the Fixed 384-PPQ Score Lattice (All MTrk Events, Track Order), One MIDI File (Piece or Movement) per Sample, UInt16

- Candidate id: `mutopia_lilypond_midi_event_delta_ticks_u16`
- Width: uint16
- Quantity: The SMF delta-time field of every track event: ticks since the previous event in the same MTrk chunk, at 384 ticks per quarter note. Chords give 0; note values give multiples such as 96/192/384 and tuplet values such as 64/128. Emitted in track order, then event order.
- Source: https://www.mutopiaproject.org/
- Resources: https://www.mutopiaproject.org/ftp/, https://www.mutopiaproject.org/ftp/BachJS/BWV772/bach-invention-01/bach-invention-01.mid, https://www.mutopiaproject.org/ftp/BachJS/BWV772/bach-invention-01/bach-invention-01.rdf, https://www.mutopiaproject.org/ftp/BlakeB/Blake_op_2/Blake_op2_no_1/Blake_op2_no_1-mids.zip, https://www.mutopiaproject.org/legal.html
- License: Per piece, from the <mp:licence> element of each piece's .rdf: Public Domain dedication, CC BY (2.5/3.0/4.0) or CC BY-SA (1.0-4.0). The builder must read each .rdf and keep only these licences.
- License evidence: https://www.mutopiaproject.org/legal.html
- License quote: All music on Mutopia may be freely downloaded, printed, copied, distributed, modified, performed and recorded. ... All the music is available under Creative Commons licenses which designate the music as free cultural works. (Creative Commons Attribution-ShareAlike 4.0/3.0/2.5/2.0/1.0; Creative Commons Attribution 4.0/3.0/2.5; Public Domain). Example per-piece RDF: <mp:licence>Creative Commons Attribution-ShareAlike 3.0</mp:licence>
- Natural record: One LilyPond-generated Standard MIDI File: a whole piece, or one movement when the piece ships a '-mids.zip' with one .mid per movement. Each sample is all MTrk delta times of that file.
- Estimated samples: 3,000
- Estimated primary values: 6,500,000
- Estimated download bytes: 45,000,000
- Estimated primary bytes: 13,000,000
- Decode path: Pure stdlib. Crawl the Apache listings under /ftp/<Composer>/<Work>/<Piece>/ with curl (the homepage states 2,124 pieces across 321 composer dirs). Fetch the .rdf (licence, LilyPond version) and the .mid or -mids.zip (opened with zipfile). Parse MThd (format, ntrks, division) and each MTrk: VLQ delta, running status, 0xFF meta and 0xF0/F7 sysex skipped by VLQ length, channel messages with 1 or 2 data bytes. Keep only division == 384 and reject files with any delta > 65535. Write u16 little-endian.
- Novelty kind: new_quantity
- Measurement type: midi_event_delta_time
- Instrument line: lilypond_engraved_score_midi_export_384ppq
- Archive collection: mutopiaproject.org/ftp
- Novelty evidence: novelty.py (run through a wrapper because of a malformed-URL crash) finds no URL or term match for mutopia/lilypond. The type midi_event_delta_time has 0 same-type and 0 same-archive matches. The only MIDI material in the corpus is MAESTRO pitch and velocity at 8 bits (downstream midi_note_pitch_u8, midi_note_velocity_u8; local maestro_midi_notes). There is no 16-bit MIDI timing family. Lakh was screened out for rights, and Groove is audio-only. No Mutopia id exists in datasets/, staging/, the registry or the ledger.
- Homogeneity: One generator: LilyPond MIDI export at a fixed 384 PPQ. All 6 probed files (LilyPond 2.10-2.16, 2007-2013) had division 384. One unit: score ticks. Velocity and tempo are not mixed in; the series is only the delta-time field. Filter on division == 384 so any odd legacy export is excluded instead of mixed in.
- Risks: (1) The median may sit near the 1,000-value floor: probed files had 926-4,248 events and short pieces or movements fall below 1,000. Expect a median of about 2,000, which the builder must verify. (2) Highly compressible, low-cardinality lattice material (zlib 7.7-17x, 9-22 distinct values per file, 50-64% zeros). That is the intent (a structured, motif-rich regime) but could be read as low-information. (3) The crawl needs about 5k small listing requests plus about 2k .rdf fetches; the builder should pace it. (4) Some pieces are CC BY-SA, which carries share-alike attribution duties. (5) Delta times are per track; meta track 0 contributes a few large values.
- Probe evidence: GET /ftp/ returned 200 (Apache index, 321 composer dirs); the homepage says '2124 pieces of music'. Fetched and decoded 6 MIDI files (about 50 KB total). bach-invention-01: div 384, 926 events, 9 distinct, zlib 16.7x, max 1536. mendelssohn-scherzo-eminor: 4,248 events, 63.7% zero, 22 distinct, zlib 17.3x, max 6144. 5.Inquietude: 3,410 events, zlib 12.3x. Blake op2 no1 -mids.zip with 3 movements: 3,207/958/986 events, zlib 7.7-13.7x, deltas such as 64/128/144 from tuplets. RDF licence examples: 'Creative Commons Attribution-ShareAlike 3.0', 'Public Domain'. legal.html quote captured.

Proposed by the autocollect scout on 2026-12-16 (transcript `.data/pipeline/logs/scout_16bit/scout.20261216_104920_190536.jsonl`).
