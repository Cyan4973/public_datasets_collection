# usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32

- Date: 2026-12-22
- Status: rejected
- Candidate dataset: USGS NAMSS, BOEM-released 1984 offshore-Texas industry survey B-87-84-TX (WesternGeco W-BG/W-T lines). 120-fold CDP-stacked marine airgun 2D sections, SEG-Y rev0 format code 1 (IBM float32), decoded exactly to little-endian IEEE float32. One sample per whole seismic line: 55 lines, 115,030 traces x 1725 samples at 4 ms, 198,426,750 values, 793,707,000 bytes.
- Source: https://walrus.wr.usgs.gov/namss/data/1984/namss.B-87-84-TX.mcs.airgun.zip (836,136,062 bytes). The central directory is pinned by sha256, and 55 members are range-fetched (477.9 MB).
- Why it looked promising:
  - US public domain. The NAMSS About page says: "Data downloaded from NAMSS are in the public domain and have no restrictions on usage or publication".
  - No NAMSS, airgun or post-stack exploration seismic material exists anywhere in the corpus, locally or downstream.
  - Natural line-level records with a clean single header regime.
  - Strict v2 STRONG: nearest fdist 0.543 (`nd:cms__collection9._0.Jet_btagCSVV2`), production gap -1.19%, no clones, fill or interleave flags.
- Failure class: hollow width (widened 16-bit integer code stored as float32)
- What happened:
  - The recipe built and verified cleanly. I re-ran `verify.sh`: exit 0 in 60 s, byte-identical to an independent `math.ldexp` IBM re-decode.
  - `gate.py` passed, with one warning: "every scanned float value is integral; check for widened integer codes".
  - Measuring the bytes confirmed the warning and showed an int16 provenance.
- Evidence:
  - 0 of 198,426,750 values are non-integral, and all lie in [-32768, 32767].
  - Exactly 366 values equal -32768 and 359 equal +32767; none equal -32767 or +32768. That is the asymmetric two's-complement int16 clip, so the 1984 processing chain quantized to int16 before the data was written as IBM float.
  - Every sampled float32 word has a low byte of 0x00 and at least 9 trailing zero mantissa bits.
  - The EBCDIC header is a blank transcription template ("SAMPLE CODE FLOATING PT", "BYTES/SAMPLE 4", even "SAMPLES/TRACE 1775" against the actual 1725), so the float declaration says nothing about the processing output.
  - The content is rich, unlike WMAP's 4-5 bits: 22.6k-30.5k distinct values per line, order-0 entropy 13.2-13.3 bits/value, zero fraction 0.7-2.4%, no dead traces.
  - All 115,030 trace hashes are distinct: the segment-named lines (055/055A/055_B etc.) do not overlap, and no line file is duplicated.
  - Rights confirmed. I fetched the NAMSS About page and the survey page with curl, and the quotes match the manifest.
  - Novelty: novelty.py found the URL only in this staging recipe; `--type/--instrument/--archive` returned 0/0/0. The nearest vocabulary entry is `subbottom_reflection_trace` (`zenodo_leconte_chirp_segy_f32`, `usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16`). This is a new source in a known modality, not the card's new modality.
  - Criteria: "Widening (u16 codes stored as f32 ...) is a gratuitous mirror". The direct precedent is `lambda_wmap_uncal_tod_radiometer_counts_f32`, rejected on 2026-12-15 because its archive-native float32 values were integral and in the 16-bit range. The IBM-float source here does not change the finding: every value round-trips losslessly through int16.
  - Minor: the README gives the line range as 470-4,537 traces (3.2-31.3 MB), but W-BG-059 has 4,626 traces (31.9 MB).
- Logs:
  - `.data/logs/usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32/download.latest.log`
  - `.data/logs/usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32/build.latest.log`
  - `.data/logs/usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32/verify.latest.log`
- Decision:
  - Rejected for the 32-bit target.
  - The material itself is good: real, novel, homogeneous, public domain, high entropy. Its honest width is int16.
  - Corpus practice restores exactly integral float containers to their integer width (`boreas_velodyne_alpha_prime_intensity_u8`, `hf_grandtour_hesai_xt32_lidar_point_intensity_u8`, `encode_hic_intrachrom_1mb_contact_counts_u32`).
  - Re-proposing at 16 bits is a different candidate id and width, so it is not done as a repair here.
- Retry conditions:
  - Re-propose as `usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16`, native little-endian int16, reusing this recipe's range-fetch, CRC and IBM decoder. It must:
    1. make build and verify fail on any non-integral or out-of-range value;
    2. take all 74 conforming lines (151,167 traces, 521,526,150 bytes, under the 1 GB cap);
    3. fix the README range;
    4. pass 16-bit novelty and Strict v2.
  - Alternatively, retry at 32 bits only if corpus policy changes to admit archive-native integral float32 regimes.
