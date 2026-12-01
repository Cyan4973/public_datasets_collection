# Magenta Groove TD-11 drum-fill PCM int16 development

## Outcome

Accepted `magenta_groove_td11_drum_fills_pcm_i16`, which collects all 646 drum-fill performances of the Magenta Groove MIDI Dataset (GMD) v1.0.0 that ship with audio. Each sample is the Roland TD-11 electronic drum module's stereo audio output, as native 16-bit PCM at 44.1 kHz.

This is new content in the existing `pcm_audio` modality. The 16-bit corpus already holds speech (LibriSpeech, FSDD), environmental clips (ESC-50), single synthesizer notes (NSynth), solo piano (Musopen Chopin), heart sounds (CirCor), bat calls, machine sound (MIMII) and the Mars SuperCam microphone. None of these is percussive drum-kit performance audio. The only other Magenta recipe is `maestro_midi_notes`, which is 8-bit symbolic piano MIDI from a different dataset. The zlsim breadth measurement is OK: the nearest family is `librispeech_dev_clean_i16`, at feature distance 0.0461, but its compressor loses 14.75% on this material, far outside the 3% compression-equivalence bound.

## Source and rights

- Source: Google Magenta, `https://storage.googleapis.com/magentadata/datasets/groove/groove-v1.0.0.zip`
- Archive pins: content-length 5,111,599,714; ETag `99db7e2a087761a913b2abfb19e86181`; x-goog-generation 1556582299849385; Last-Modified 2019-04-29 23:58:19 GMT
- Central directory: offset 5,111,313,275; 286,341 B; 2,315 entries; SHA-256 `1020c8fd18f95beed44b3c92abdcc11b6d8937bd2d66ceca09ba3796beef2537`
- License: CC BY 4.0

The dataset page states: "The dataset is made available by Google LLC under a Creative Commons Attribution 4.0 International (CC BY 4.0) License." Its Download section says the zip contains "the MIDI and WAV files", so the audio is part of the licensed dataset. The archive's own `groove/LICENSE` (SHA-256 `d8902a29b2ee2387c1d3ae16f6bcac9e0dcf06c8979864255612f9f1177275f0`) carries the CC BY 4.0 statement, and `download.sh` re-checks it on every run. Attribution to Google LLC / Magenta and Gillick et al., ICML 2019, is recorded in the manifest. Drummers are anonymized, and the audio contains no voices.

## Shape and conversion

- **Natural record:** one fill take, which is one WAV member of the zip.
- **Selection:** every central-directory member whose name ends in `.wav` and contains `_fill_`. That gives 646 members: drummer1 408, drummer7 234, drummer3 4. `info.csv` lists 647 fills; one (`drummer2/session2/5_rock_130_fill_4-4`) has no audio upstream.
- **Exclusions:** beat WAVs (median about 8 MB each, about 6 GB in total) and all MIDI files.
- **Download:**
  - It range-GETs the 64 KiB tail and the exact central directory, then one exact local-header-plus-DEFLATE range per member. That is about 255 MB in total; the 5.1 GB zip is never fetched whole.
  - Each member is inflated with raw zlib. The DEFLATE stream must end exactly at the range end, and the CRC-32 and size must match the pins.
  - `selection.tsv` is re-derived from the live central directory and must equal the pinned copy byte for byte.
- **Conversion:**
  - The RIFF chunks are walked. There is a JUNK chunk before `fmt `, and LGWV, ResU, `cue `, LIST and bext chunks follow `data`.
  - `fmt` must be (1, 2, 44100, 176400, 4, 16).
  - The `data` chunk is written verbatim as raw little-endian interleaved L/R int16. There is no resampling, trimming or remixing.
- **Degeneracy policy** (fatal in both build and verify): a constant sample, fewer than 1,024 distinct values, more than 90% exact zeros, or L==R on more than 95% of frames.
- **Informational flags:** `near_silent`, `clipping` and `zero_majority`. Nine fills have more than 50% zeros (maximum 0.624), all from exact digital silence before the first hit in bar-aligned takes. They are kept untrimmed.

## Accepted output

- Primary samples: 646
- Primary values: 170,113,222
- Primary bytes: 340,226,444
- Values per sample: minimum 143,026, median 211,680, maximum 3,369,240 (1.6 s to 38.2 s)
- Global min/max: -32,659 / 32,391; rail fraction 0 in every sample
- Peak |x| per sample: 1,747 to 32,659 (median 17,639)
- Distinct values per sample: 2,519 to 29,613 (median 14,132)
- Zero fraction: median 0.0036, maximum 0.624 (9 `zero_majority` samples)
- L==R frame fraction: median 0.0055, maximum 0.624 (only during leading silence)
- Styles: rock 129, funk 107, hiphop 61, afrocuban 53, jazz 51, punk 51, latin 46, neworleans 40, soul 35, country 27, gospel 18, reggae 16, pop 12; tempo 60 to 148 bpm; all 4/4
- Upstream split: train 518, validation 76, test 52

## Judge checks

- **Gate:** `gate.py staging/magenta_groove_td11_drum_fills_pcm_i16` passed with no warnings.
- **verify.sh:** I ran it myself and it reported `samples=646 total_bytes=340226444 errors=0`. The verifier uses its own RIFF walker, requires byte equality with each WAV data chunk, and recomputes every index statistic and flag from the stored int16 values.
- **Local-only build:** `build.sh` and `verify.sh` contain no network calls. `download.latest.log` shows a completed run with 646 members fetched.
- **Bytes:** I decoded 10 samples (random plus extremes) with stdlib `array`.
  - Lag-1 autocorrelation is 0.88 to 0.999 and L/R correlation is 0.86 to 0.96, so the channels are genuinely stereo, not dual-mono.
  - The envelopes show discrete drum transients with decays.
  - The quietest sample (afrocuban-rhumba_110, peak 1,747) contains real soft hits.
  - The 9 zero-majority samples have exact-zero leading silence, then normal hits (e.g. gospel_120: 54,952 silent frames, then peaks of 10k to 12k).
- **Duplicates:** all 646 SHA-256s are distinct. Among the 4,168 same-length pairs, the most envelope-similar pair (consecutive rhumba takes, correlation 0.88) has a waveform cross-correlation of only 0.447. These are distinct performances.
- **Rights:** I fetched the dataset page and confirmed its license sentence and that the zip includes the WAVs. I read the in-archive LICENSE and README. A grep of every script found no credentials.
- **Novelty:** `novelty.py` checks by URL, by terms (groove, drum, td11, e-gmd, gillick, percussion, magentadata) and by breadth keys found no prior Groove or E-GMD material locally, in the registry or downstream. There are 12 existing `pcm_audio` families, none with the same instrument line or archive.
- **Minor note:** the builder summary says every WAV runs past its MIDI duration. In fact 57 of 646 WAVs are shorter than `info.csv` duration, by up to 1.9 s. The README's wording ("often longer") remains accurate, and the WAVs are upstream's unmodified files, so this is not a defect.
