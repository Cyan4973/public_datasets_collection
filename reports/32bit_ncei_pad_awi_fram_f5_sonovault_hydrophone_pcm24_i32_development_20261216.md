# AWI FRAM F5-17 Sonovault SV1088 hydrophone 24-bit PCM int32 development

## Outcome

Accepted `ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32`: raw underwater acoustic-pressure ADC codes from the Develogic Sono.Vault SV1088 passive-acoustic recorder (RESON TC4037-3 hydrophone, 808 m depth) on AWI FRAM Observatory mooring F5-17 in Fram Strait (79.00 N, 5.67 E), 2016–2017.

This is the first underwater-acoustic **waveform** family at 32 bits. The corpus already holds a 16-bit hydrophone waveform family, `noaa_nefsc_sbnms_maru_hydrophone_i16` (Cornell MARU, 12-bit ADC, 2 kHz, from a different NEFSC collection in the same NCEI bucket), and a float32 spectral-level family, `mbari_mars_hydrophone_hmd_psd_f32` (spectra, not waveforms). Novelty kind: new content in a known modality, from a new instrument line and institution, not a width variant of an existing source file.

## Source and rights

- Data objects: 8 pinned FLACs under `gs://noaa-passive-bioacoustic/fram/audio/fram_f5-17_sv1088/audio/` (NOAA NCEI Passive Acoustic Data, NODD), read over anonymous HTTPS and pinned by GCS md5, size and STREAMINFO MD5.
- Download: 412,099,058 bytes of FLAC (49,360,402 to 53,183,676 B per file) plus about 250 kB of metadata and per-day listings.
- Publisher of record: PANGAEA, doi:10.1594/PANGAEA.956286 (Thomisch, Spiesecke, Boebel 2023).
- License: CC BY 4.0. The PANGAEA JSON-LD declares `"license": "https://creativecommons.org/licenses/by/4.0/"` and `"conditionsOfAccess": "unrestricted"` for "Passive acoustic monitoring data recorded by recorder SV1088 at mooring F5-17 in Fram Strait in 2016/2017". The sha256-pinned deployment XML in the bucket (`ARKF05-17_SV1088_1_1.xml`) states `<license>CC-BY 4.0</license>` in the segment record of this exact recorder. download.sh asserts both.
- No personal data: ambient ocean sound at 808 m.

## Shape and conversion

- Natural record: one continuous 10-minute recorder FLAC (STREAMINFO 48000 Hz, 1 channel, 24 bps, 28,800,000 samples). One file = one sample; nothing is trimmed or concatenated.
- Selection rule: dates 2016-08-10 + 45·k days (k = 0..7); on each date, the first file starting at or after 12:00:00 UTC. All picks fall strictly inside the single quality-controlled segment (analysis window 2016-07-24 17:53 to 2017-07-18 16:38, gain 41.9 dB, 48 kHz/24-bit), so the deployment and recovery days are excluded. Eight whole files is the cap-bound maximum (8 × 115.2 MB).
- Conversion: `ffmpeg -f s24le -acodec pcm_s24le` (no resampling or dither). The full-stream MD5 must equal the STREAMINFO MD5 (bit-exact lossless decode). Each 3-byte code is then sign-extended to an int32 LE value. This is the same 24-in-32 representation as the accepted `ia_open_goldberg_ishizaka_24bit_piano_pcm_i32` and `openneuro_ds002778_biosemi_rest_eeg_counts_i32`.
- Degenerate-output policy, identical in build and verify: fatal if any file is constant, has more than 1% zeros or more than 0.01% values at ±2^23, a non-uniform low byte, under 1% of values outside int16, or any 10-s block with sd below 1000.

## Accepted output

- Primary series: `fram_f5_sv1088_hydrophone_pcm_s24_in_i32` (int32, little-endian)
- Samples: 8 (f5_20160810T120553, f5_20160924T120622, f5_20161108T120308, f5_20161223T120335, f5_20170206T120402, f5_20170323T120433, f5_20170507T120501, f5_20170621T120527)
- Values: 230,400,000 (28,800,000 per sample; 1.333 h of audio)
- Bytes: 921,600,000 (115,200,000 per sample)
- Per-file sd: 21,315 to 117,693 codes. Per-file range: from -130,180..69,200 (2017-05-07) to -995,500..1,144,875 (2016-09-24).
- Mean (DC offset): -28,517 to -28,743 codes in every file.
- Values outside int16: 42.5% to 79.5%. Low-byte max share: 0.00393 to 0.00395. Clips: 0. Zero fraction: ≤ 8.72e-6.
- Strict v2 (driver): OK. best_bf 2.214, top op `zl.delta_int`, production gap -0.47%. The nearest family is `tr_ood:ta_hyperion_infrasound_bdf_40sps_counts_i32` (fdist 0.126, d_bf 0.178, c_top3 0.178). There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Weak points

- Only 8 samples, because each whole 10-minute record is 115.2 MB as int32. Sharding is out of scope under the collect-not-prepare rule.
- The top byte is pure sign extension: values never approach ±2^23 (peak 1.14M), and on average about 18 of the 24 bits carry signal.
- Energy is concentrated at low frequencies: 58–98% of variance lies below 50 Hz, and 10–56% below 5 Hz. The publisher's quality record marks everything below 8 Hz as outside the effective SonoVault bandwidth for MANTA spectral products. The recipe stores the recorder's raw output unmodified, so this is a property of the material, not a defect.
- On compression the family is close to local `earthscope_ta_hyperion_infrasound_bdf_i32` (d_bf 0.020, c_top3 0.076). Only the feature distance (0.170 against the 0.15 threshold) separates them.
- The README's "peaks of about 420k" refers to prefix probes; the full files peak at 1,144,875 codes.

## Judge checks

- `python3 tools/autocollect/gate.py staging/ncei_pad_awi_fram_f5_sonovault_hydrophone_pcm24_i32`: PASS, no warnings.
- `bash staging/.../verify.sh`: 8/8 ok in about 70 s. Independent ffmpeg s32le re-decode, stored == word>>8, repacked 24-bit MD5 == STREAMINFO MD5, all index statistics recomputed.
- build.sh reads only local FLACs and runs local ffmpeg (no network). The download log shows `flac_files_ok count=8 bytes=412099058`, matching the pinned-table sum.
- Stdlib byte inspection over all 8 sample files:
  - byte3 == sign(byte2) for every value (honest sign extension);
  - zero duplicated 1-second blocks;
  - LSB odd share 0.499–0.501;
  - per-minute DC stable around -28.6k;
  - lag-1 autocorrelation 0.970–0.999;
  - a Goertzel scan on 100 Hz block means gave dominant peaks that change from file to file (0.07–4 Hz in some, 10–13 Hz in others), with 12–25% of variance above 500 Hz in quiet files. This is broadband, not a single electronic tone.
- Rights: I opened the downloaded PANGAEA JSON-LD (CC BY 4.0, unrestricted, names SV1088 / F5-17) and the deployment XML (`CC-BY 4.0` in SegmentInfo). The bucket JSON confirms one sampling entry (48000/24), one gain entry (41.9 dB) and quality "Good" from 8 Hz to 48 kHz. No credentials appear in any script.
- Novelty: `novelty.py --terms sonovault fram_f5 PANGAEA.956286 SV1088 fram/audio` matches only this candidate. `--type underwater_acoustic_pressure` finds only the 16-bit MARU recipe, and `--vocabulary` shows no 32-bit hydrophone waveform. `novelty.py --url` crashes in the tool (malformed URL in an existing recipe), so I relied on term and manual greps.
