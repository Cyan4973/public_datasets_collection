# LibriVox MP3 granule global_gain uint8 development

## Outcome

Accepted `internetarchive_librivox_mp3_granule_global_gain_u8`. Each sample is the per-granule
MPEG Layer III `global_gain` sequence of one complete LibriVox chapter MP3, read from the
frame side information of the Internet Archive's uniform '64Kbps MP3' derivatives.

This is the first audio-codec side-information family in the corpus. LibriVox audio already
exists locally as `internetarchive_librivox_hires_speech_f32`: 192 kHz float32 PCM masters from
two Geoffrey Edwards items, which this recipe excludes. That recipe holds a different quantity
from different files. The novelty kind is therefore `new_quantity`, not a new modality.

## Source and rights

- Source: Internet Archive `librivoxaudio` collection, `https://archive.org/download/{identifier}/{file}`
- Files: 476 `<chapter>_64kb.mp3` derivatives (`source=derivative`, `format='64Kbps MP3'`), one per item.
  Each is the lexicographically first such file of every 20th of 9,881 eligible identifiers.
  Eligible means: public-domain licenseurl, `_librivox[0-9]*$`, addeddate in [2012-07-01, 2021-08-01).
  Of the 495 probed items, 19 were dropped as LAME 3.98r/3.100 encodes and not replaced.
- Pinning: identifier, file, size, MD5 (from archive.org /metadata), Info-frame frame count and
  audio byte count are pinned per row in `sources.tsv`.
- Download: 3,521,427,314 bytes (driver cap 5 GB).
- License: public domain. LibriVox states: "all our recordings are public domain ... This means
  anyone can use all our recordings however they wish (even to sell them)". Each item's archive.org
  licenseurl is PD Mark 1.0 (458 items) or CC0 1.0 (18 items), and `download.sh` re-checks it for every item.

## Shape and conversion

- Natural record: one chapter MP3, giving one sample of all its audio granules in frame order.
  MPEG-2 has one granule per frame, and the files are mono.
- Profile gate: every frame header must be MPEG-2 Layer III, 64 kbit/s, 22050 Hz, single channel,
  no CRC. The leading LAME Info tag must be exactly (LAME3.99r, CBR, 11 kHz lowpass, ATH/flags 20,
  64 kbps, misc 66, preset 64).
- Audio-span checks: the audio frame count must equal the Info frame count, and the audio byte span
  must equal the Info byte count.
- Decode: skip `main_data_begin` (8), `private_bits` (1), `part2_3_length` (12) and `big_values` (9),
  then copy `global_gain` (8 bits) as uint8. There is no Huffman or audio decoding and no remap.
- Discarded: the Info frame, ID3v2/ID3v1/APE tails, and 11 UTF-8-inflated 129-152-byte ID3v1 tails.
  The README says 13; the index shows 11.
- Kept: priming granules.
- Meaning: global_gain is the quantizer step exponent (step = 2^((gg-210)/4)). It follows the speech
  loudness and bit-allocation envelope at about 38.3 values per second, and 210 marks digital silence.

## Accepted output

- Primary samples: 476 (476 distinct projects; addeddate 2012-2021; 414 eng, 18 spa, 12 deu, 7 nld, 5 fre, others)
- Primary values / bytes: 16,819,462 / 16,819,462 (uint8)
- Minimum / median / maximum sample: 1,649 / 28,805 / 163,009 values
- Value range: 0-210, 170 distinct values; 98% of values fall in 120-180
- Aggregate SHA-256 (over per-sample sha256): `b91caea83dee7e9fe47c7ef4cbf0f6cc7554adcfed69c0d61c26ca9405b67582`
- Strict v2: OK. Nearest family is `local:hprc_revio_fiberseq_hifi_pulse_width_u8` at fdist 0.2547;
  best_bf 1.67 (`zl.delta_int`), gap -0.74%. No redundant, sibling, fill or interleave flags.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`: run by the judge. It passed: the selftest, the independent re-extraction of every
  sample with byte equality, the index/manifest consistency checks, and the degeneracy checks.
- Independent re-extraction: the judge wrote a third reader (72-bit integer unpack, own bitrate table,
  no shared code). It matches all 476 samples byte for byte.
  - All 16,819,938 frames share one header tuple: 16,819,462 audio frames plus 476 Info frames.
  - big_values max is 261 and window_switching is set in 17% of granules. Both are consistent with
    real LAME side info rather than a misaligned field.
- Value statistics:
  - per-sample H0 is 4.69-6.11 bits; the mode fraction is at most 0.143;
  - 8.5% of values repeat their predecessor, and the deltas are centred near 0;
  - the only shared 64-byte windows are 210 silence runs (longest 393 granules); there are no near-duplicates.
- Rights: the judge read the locally fetched LibriVox page text and confirmed all 476 licenseurl JSONs
  (458 PD Mark 1.0, 18 CC0 1.0). No credentials appear in any script.
- Novelty:
  - `novelty.py` crashed on an unrelated corpus URL (`https://www.exomol.com${links[0]}`), so it was run
    through a /tmp wrapper that skips unparsable URLs.
  - No MP3 or audio-codec side-information family exists locally, in the registry, the ledger or downstream.
  - `--type`/`--instrument`/`--archive` each return 0 matches.
  - Representation precedent: accepted e8m0 block-scale exponents (u8) and JPEG quantized DCT coefficients (i16).
- Volume: the 1:209 extraction ratio is accepted because the field is spread through every 208-byte
  frame (no leaner source exists) and the 16.8 MB kept signal is substantial. The population is huge,
  so a stride-20 bounded subset is appropriate.
- Minor documentation nit, not affecting bytes: the README states 13 oversized ID3v1 tails and 196
  untagged files, while the index shows 11 and 198.
