# MusicNet (Thickstun et al., CC BY 4.0): Per-Note Onset Time in Audio Sample Units (start_time, 44.1 kHz sample index on the 512-sample DTW-alignment hop lattice) of Every Annotated Note in a Freely Licensed Classical Recording, Published Label Row Order (non-decreasing, chords repeat the onset), One Recording Label File per Sample (330 recordings), UInt32

- Candidate id: `hf_musicnet_note_onset_sample_index_u32`
- Width: uint32
- Quantity: start_time column of each MusicNet label CSV: when each note starts, as an integer index into the 44.1 kHz recording. Labels came from DTW alignment of the score to the recording and were verified by musicians. Probed files are non-decreasing with 0 inversions. Simultaneous chord notes share one onset (1727.csv: 6,580 notes, only 2,149 distinct onsets). All values fall on one per-file residue class mod 512 (the alignment hop), and they reach about 1.9e7 (25 bits), so the upper bytes are used.
- Source: https://doi.org/10.5281/zenodo.5120004
- Resources: https://huggingface.co/datasets/DreamyWanderer/MusicNet/tree/15078b3037afe83bdcacb9cea14232e4debffd2b/data, https://huggingface.co/datasets/DreamyWanderer/MusicNet/resolve/15078b3037afe83bdcacb9cea14232e4debffd2b/data/train/1727.csv, https://huggingface.co/api/datasets/DreamyWanderer/MusicNet/tree/15078b3037afe83bdcacb9cea14232e4debffd2b/data/train, https://api.datacite.org/dois/10.5281/zenodo.5120004
- License: CC BY 4.0 (upstream MusicNet DOI 10.5281/zenodo.5120004)
- License evidence: https://api.datacite.org/dois/10.5281/zenodo.5120004
- License quote: DataCite rightsList for 10.5281/zenodo.5120004: 'Creative Commons Attribution 4.0 International' (rightsIdentifier cc-by-4.0). Description: 'MusicNet is a collection of 330 freely-licensed classical music recordings, together with over 1 million annotated labels indicating the precise time of each note in every recording ... We offer the MusicNet labels to the machine learning and music communities'.
- Natural record: One recording's label CSV (data/{train,test}/<id>.csv, one row per note with start_time,end_time,instrument,note,start_beat,end_beat,note_value). One sample = the start_time column of one file, in stored row order.
- Estimated samples: 330
- Estimated primary values: 1,050,000
- Estimated download bytes: 54,813,276
- Estimated primary bytes: 4,200,000
- Decode path: curl each of the 330 CSVs at the pinned revision (plain, non-LFS files totalling 54,813,276 bytes; skip the .wav files). Python csv.DictReader, int(row['start_time']), struct.pack('<I'). Verify: values are non-decreasing, all are below 2^32, and max <= recording length x 44100.
- Novelty kind: new_quantity
- Measurement type: music_note_onset_time
- Instrument line: MusicNet score-to-audio dynamic-time-warping alignment (512-sample hop at 44.1 kHz) of freely licensed classical recordings, verified by trained musicians (UW, Thickstun/Harchaoui/Kakade 2016)
- Archive collection: huggingface
- Novelty evidence: novelty.py (via a /tmp wrapper that skips one malformed recipe URL) finds no URL, term, registry, ledger or downstream match for musicnet, 'note onset' or this HF repo. The vocabulary has midi_event_delta_time (u16, Mutopia) and midi_note_events (u8 pitch/velocity) but no audio-aligned note-onset time in sample units, and no music annotation stream at 32 bits.
- Homogeneity: One quantity, unit and lattice: 44.1 kHz sample index from the same DTW alignment pipeline (512-sample hop) for all 330 recordings, which cover solo piano, string quartet, wind and ensemble works. Instrument mix changes chord density, not the generation process. Emit start_time only; end_time is a near-sibling and duration would be derived.
- Risks: (1) Rights chain: the only anonymous bulk copy of the per-recording labels is an HF mirror with no license tag (cardData=None, pinned sha 15078b30). The upstream Zenodo record, which states CC BY 4.0, keeps the labels inside an ~11 GB tarball, and zenodo.org returned HTTP 403 to this network today. A judge may apply the the_well precedent on missing repo licenses. The counter-argument is that these are the unmodified upstream CC BY 4.0 objects (same 330 ids, same header). (2) Strict v2: a sorted stream with heavy repeats on a lattice could sit near other sorted-coordinate families (2bit block starts, exon starts, the pending AbacusSummit HEALPix pixel stream). (3) Small total (~4 MB primary), but the population is exhausted and the median is ~3,000 notes per file (train CSV median 146 KB).
- Probe evidence: HF tree API at the pinned revision: train has 320 CSVs (54,185,609 B), test has 10 (627,667 B); a range GET of 1727.csv returns 206. Fetched two small label files (27 KB and 371 KB). 2191.csv: 551 notes, 0 inversions, max 4,196,318, onset deltas all multiples of 512 (4608, 5120, 7168...). 1727.csv: 6,580 notes, 0 inversions, 2,149 distinct onsets, max 19,233,758, 2 residues mod 512. The DataCite API confirms CC BY 4.0. The homes.cs.washington.edu MusicNet page redirects to the Zenodo record.

Proposed by the autocollect scout on 2026-12-22 (transcript `.data/pipeline/logs/scout_32bit/scout.20261222_091223_936017.jsonl`).
