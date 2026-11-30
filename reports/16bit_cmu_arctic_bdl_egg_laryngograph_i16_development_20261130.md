# CMU ARCTIC BDL electroglottograph (laryngograph) int16 development

## Outcome

Accepted `cmu_arctic_bdl_egg_laryngograph_i16`: the electroglottograph (EGG) channel of every original recording of the CMU ARCTIC US English male speaker `bdl`, kept as native int16 PCM codes, one sample per utterance.

An EGG measures transverse electrical admittance across the larynx, which tracks vocal-fold contact area. Voiced speech shows quasi-periodic glottal cycles at F0, with a sharp closing edge and a slow opening, on a drifting AC-coupled baseline. No electroglottography or laryngograph material existed in the local or downstream corpus at any width. The nearest families are microphone audio (`pcm_audio`, e.g. `librispeech_dev_clean_i16`), surface biopotentials and clinical monitor waveforms, which are all different transducers. The zlsim gate measured breadth OK: the nearest family is `downstream:mouse_extracellular_voltage_i16` at distance 0.0937.

## Source and rights

- Source: festvox.org (CMU LTI) `cmu_arctic/orig/cmu_us_bdl_arctic-WAVEGG.zip`, Last-Modified 2003-09-15. The host is plain HTTP only.
- Bytes: 379,550,478
- Whole-file SHA-256: `f7576090cd53fa02f5823c3d02932c7dae8303017059133fc5c849bca216be37`
- Central directory + EOCD SHA-256 (bytes 379,439,117 to end): `7c657cb67be2568e1dbc1d86d377cd0b85588ab6f2f20a0c74f47b011842eb5d`
- Members: 1137 (1131 `orig/arctic_[ab]NNNN.wav`, README, COPYING, `etc/txt.done.data`, and 3 directory entries)
- License: CMU ARCTIC voice licence (`LicenseRef-CMU-ARCTIC`)

`cmu_us_bdl_arctic/COPYING` ships inside the pinned zip itself: "This voice is free for use for any purpose (commercial or otherwise)". Its conditions are to retain the notice, mark modifications and not delete the authors' names. The recipe README reproduces the notice verbatim and adds a modification notice: channel 1 de-interleaved, RIFF header and speech channel dropped, no value changed. The recordings are of a consenting voice talent in a public TTS database, identified only by the label `bdl`. The speech microphone channel is not emitted.

## Shape and conversion

Each natural record is one utterance WAV: RIFF PCM, format tag 1, 2 channels, 32000 Hz, 16 bit, block align 4, asserted on every file by walking the RIFF chunks. The release README defines the channels: "orig/ stereo signal plus Electroglottograph at 32KHz ... `ch_wave -c 1 ... -o lar/arctic_a0001.lar`". Channel 1 is de-interleaved and written unchanged as little-endian int16. There is no scaling, filtering, resampling, cropping or concatenation.

A per-file channel-identity check keeps a file only when roughness(ch1) × 3 ≤ roughness(ch0). Roughness is mean |Δx| / mean |x − mean|. Every file passed: EGG roughness is at most 0.0226, speech roughness at least 0.113, and the smallest ratio is 5.70. The laryngograph hits both ADC rails in some files, and these values are kept as honest saturation. Per-file counts are in the index fields `clip_count_neg32768` and `clip_count_pos32767`.

`arctic_a0507` is absent upstream, so the population is 1131 rather than 1132. The jmk and slt WAVEGG zips are different speakers and sessions and are excluded.

## Accepted output

- Source WAVs validated: 1131. Skipped: 0
- Primary samples: 1131 (592 from the `a` set, 539 from the `b` set)
- Primary values: 108,029,154
- Primary bytes: 216,058,308
- Minimum sample: 40,320 values (1.26 s)
- Median sample: 94,080 values (2.94 s)
- Maximum sample: 192,639 values (6.02 s)
- Global range: −32768 to 32767. Saturation: 39,020 values at −32768 in 292 files and 48,683 values at +32767 in 173 files (0.081% of values; worst file 2.6%)
- Distinct values per sample: 16,476 to 48,586 (median 29,817). Maximum single-value share: 1.74%

## Judge checks

- `tools/autocollect/gate.py` passed with no warnings. I ran `verify.sh` myself: it exited 0 in 44.7 s and byte-compared all 1131 samples against an independent hand-parsed zip, zlib and `wave` decode, with 0 skipped.
- `build.sh` reads only the local zip. `download.sh` uses anonymous curl with no credentials, and pins size, whole-file SHA-256, CD SHA-256, member inventory, CRCs, COPYING text and WAV headers.
- Bytes: decoded with `struct '<h'`. In voiced windows of a0001 and b0300, DEGG autocorrelation gives F0 of 104–139 Hz (corr 0.6–0.74), which fits an adult male voice. In a voiced window of a0001, read directly from the zip, ch1 shows slow rise and decay cycles with a sharp edge of about −15,000 codes within 8 samples (dmin −2941 vs dmax 979). ch0 in the same window is broadband speech. The emitted sample equals the ch1 bytes. All 1131 SHA-256 values are unique, and per-file means are near 0.
- Homogeneity: the `a` and `b` sets differ only in level (median roughness 0.0157 vs 0.0167, median range 61k vs 56k codes). They share one rig, format, channel and process.
- Rights: I read COPYING and README from inside the pinned zip.
- Novelty: `novelty.py` URL, term, type, instrument and archive queries found no comparable material locally or downstream. The 'egg' and 'arctic' substring hits are false positives. zlsim breadth is OK at 0.0937 and there are no fill warnings.
- Minor gap, not blocking: verify does not compare the index field `clip_count_pos32767`. The bytes it derives from are byte-compared.
