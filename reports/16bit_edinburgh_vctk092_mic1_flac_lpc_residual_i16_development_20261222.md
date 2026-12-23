# VCTK 0.92 mic1 FLAC prediction residual int16 development

## Outcome

Accepted `edinburgh_vctk092_mic1_flac_lpc_residual_i16`. Each sample is the stored FLAC prediction residual `e[n] = x[n] - pred[n]` of every FIXED and LPC subframe of one VCTK 0.92 utterance FLAC. Values are in frame order, without warm-up samples. These are the integers the encoder wrote into the Rice/Rice2 residual partitions of the files the corpus itself distributes.

This is the first codec prediction-residual stream in the corpus at any width. The nearest relatives hold different quantities:
- `ia_hamilton_soundscape_flac_lpc_qlp_coeffs_i16`: the predictor coefficients of the same libFLAC build;
- `ia_musopen_kickstarter_mp3_quantized_spectral_lines_i16`: MP3 MDCT lines;
- the 8-bit MP3/Vorbis side-information families;
- `librispeech_dev_clean_i16`: speech PCM, also present downstream as `librispeech_dev_clean_pcm16`.

## Source and rights

- **Source:** the CSTR VCTK Corpus 0.92 on Edinburgh DataShare (handle 10283/3443, DOI 10.7488/ds/2645), bitstream `VCTK-Corpus-0.92.zip`: 11,747,302,977 bytes, MD5/ETag `8a6ba2946b36fcbef0212cad601f4bfa`.
- **License:** CC BY 4.0.
  - DSpace `dc.rights` reads "Creative Commons Attribution 4.0 International Public License".
  - The corpus README.txt COPYING section names CC BY 4.0 with the legal-code URL.
  - `license_text.txt` is the full legal code.
  - `download.sh` re-checks all three, plus the pinned README and licence MD5s, on every run.
  - Attribution: Yamagishi, Veaux and MacDonald, CSTR, University of Edinburgh.
- **Access:** the zip is never fetched whole.
  - `download.sh` takes the 12.9 MB ZIP64 central-directory tail and re-derives the selection, which must equal `sources.tsv`.
  - It then fetches 660 exact member ranges, 87,880,532 bytes in total. Each response must be a 206 with the exact Content-Range and the pinned ETag.
  - Each member is checked against its pinned CRC32 and size, the STREAMINFO profile, total_samples and MD5, and the vendor string.

## Shape and conversion

### Selection

- All 110 speakers, sorted by id; p280 and p315 have mic1 files only.
- For each speaker, the mic1 files under `wav48_silence_trimmed` are sorted by name, and the 6 at indices `floor((2i+1)n/12)` are taken. The lowest utterance number picked is 21, and most picks are past the shared opening passages.
- mic2 (Sennheiser MKH 800) is never fetched.

### Decoding

- `scripts/flacres.py` (build) is adapted from the accepted Hamilton decoder. `scripts/flacbits.py` (verify) is an independent bit-string decoder.
- Both decoders fully decode every frame:
  - CRC-8 on every header and CRC-16 on every frame;
  - consecutive frame numbers and 4096-sample blocks;
  - FIXED/LPC prediction rebuilding the PCM, whose MD5 must equal the STREAMINFO and pinned MD5.
- Profile: vendor `reference libFLAC 1.3.1 20141125`, 48 kHz, mono, 16 bit, blocksize 4096.

### Output layout

- **Primary:** `flac_lpc_residual_i16`, one raw little-endian int16 file per utterance.
- **Excluded:** warm-up samples, coefficients, precision, shift and Rice parameters. Per-file subframe counts are kept in `build_stats.json` and in the index as auxiliary bookkeeping only.
- **Drop policy:** a file with any residual outside int16 is dropped whole, never clipped. Two files are dropped: `p229_096_mic1` (frame 15, [-40317, 20213]) and `p283_040_mic1` (frame 5, [-43228, 27347]). `verify.sh` re-derives the same drop set.
- **Representation:** declared `derived_operational_numeric`, as a codec artifact of one pinned encode.

## Accepted output

| Measure | Value |
|---|---|
| Samples | 658 (one utterance each), 110 speakers (108 with 6, p229/p283 with 5) |
| Pinned files | 660 (2 dropped by the int16 policy) |
| Primary values | 101,443,234 |
| Primary bytes | 202,886,468 |
| Downloaded member bytes | 87,880,532 ranges (87,853,235 B inflated FLAC) + 12,911,844 B tail |
| Smallest sample | 69,719 values (p257_037_mic1) |
| Median sample | 149,911 values |
| Largest sample | 546,234 values (p293_368_mic1) |
| Value range | -25,680..32,746 |
| Distinct values | 13,484 overall; at least 507 per sample |
| Largest single-value share | 6.2% (per sample, max) |
| Per-sample std | 29.7-684.3 |
| Subframes | 22,966 LPC (orders 2:131, 3:1,005, 4:1,875, 5:2,777, 6:1,960, 7:3,831, 8:11,387; precision 12), 2,221 FIXED (0:5, 1:1,365, 2:845, 3:6), 0 CONSTANT, 0 VERBATIM, 0 wasted-bits, 0 escape partitions |
| Warm-up values excluded | 157,408 |

- **Aggregate SHA-256** of the primary samples, concatenated in sample_path order: `25df8791ffd7234d74aec61242181bf3573b2ce164369377ec349f53864bded3`.
- **Strict v2: OK.**
  - Nearest family: `tr_ood:v16_nb_iot_iq_ci16` (fdist 0.228, d_bf 0.083, c_top3 0.085, gap -0.36%).
  - Candidate: best op `zl.tokenize_numeric_sorted` (best_bf 2.078), gap -0.7%.
  - No redundant, sibling or fill warnings; one advisory lag-5 interleave warning (see Judge checks).

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **Verify.** I ran `verify.sh` myself and it exits 0.
  - The selftest passes: 140 synthetic frames covering every subframe kind, wasted bits and escapes.
  - All 660 files decode in both decoders with PCM MD5 equal to STREAMINFO.
  - All 658 samples are byte-identical to the build output, and the drop sets agree.
  - Index min/max and manifest totals match.
  - `build.sh` reads only local FLACs, and no build or verify script touches the network.
- **Decoders.** I read `flacres.py`, `flacbits.py`, `build_samples.py` and `verify_samples.py`.
  - The residual zigzag decoding, partition order handling (first partition shortened by `order`), fixed predictor tables and LPC shift are correct in both.
  - The rebuilt PCM MD5 matches on real data, which proves every stored residual bit-exact.
- **Bytes.** I read 10 samples and aggregates over all 658 with `array('h')`.
  - Values are zero-mean, heavy-tailed and Laplacian-like: 41.9% within ±8, 0.5% above 1023 in magnitude.
  - The signal is strongly non-stationary: block std ranges from about 5 to 1955 within one file.
  - Some short-lag correlation is left over (lag-2 up to -0.38).
  - The distribution is centred at +0.5 (1 vs 0 and -1 vs 2 are equally frequent). This is the floor bias of libFLAC's arithmetic-shift predictor, a genuine codec signature rather than a local re-prediction.
  - The int16 width is honestly used: the range reaches ±25k-32k.
- **Near-duplicates.** All 658 SHA-256s are distinct, and so are the leading 2,048 values of every sample. Sample sizes follow utterance length.
- **Interleave advisory.** Lag 5 with ratio 0.0004. The stream is mono and single-component: both decoders enforce channels == 1 and channel-assignment code 0. No de-interleave stride exists, so this is a false positive.
- **Representation.** The VCTK 0.92 release is itself FLAC. The values are integers stored in the publisher's pinned, checksummed files, not a local encode. The same kind of artifact was accepted as Hamilton FLAC QLP coefficients and the MP3 codec-internal families. `derived_operational_numeric` is the conservative label.
- **Rights.** I opened the local `item.json` (`dc.rights` CC BY 4.0), the README.txt COPYING section and `license_text.txt` (CC BY 4.0 legal code). The licence covers the whole corpus, including the FLAC members. No script contains a credential.
- **Personal data.** Speakers appear only as corpus ids. The corpus is consented open read speech, the same category as the accepted LibriSpeech family. Residuals cannot be rebuilt into PCM without the excluded warm-up samples and coefficients.
- **Novelty.**
  - `novelty.py --url` crashes with "Invalid IPv6 URL" (a known tool bug). A grep of the committed manifests for `datashare.ed.ac.uk` found only the unrelated IDEAL energy recipe.
  - `--terms` finds nothing in the registry or downstream.
  - `--type/--instrument/--archive` return 0/0/0.
  - The downstream 16-bit list has speech PCM but no residuals.
  - Labelled `new_quantity`: audio codec internals and speech PCM exist, but codec prediction residuals do not.
- **Volume.** 202.9 MB of primary data comes from about 101 MB of targeted ranges. 658 utterances span all 110 speakers, which is well above the ~100 MB downstream subsample and far below the 1 GB cap.
- **Minor.** The card estimated 1,650 samples; the builder chose 6 per speaker (660 pinned), and the README and manifest state the realized 658. The 0.3% drop is documented, and verify.sh enforces it independently.
