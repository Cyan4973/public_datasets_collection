# USGS National Archive of Marine Seismic Surveys (NAMSS, public domain): BOEM-released industry 2D multichannel airgun survey B-87-84-TX (WesternGeco W-BG/W-T lines, offshore Texas, 1984). 120-fold CDP-stacked reflection amplitudes (SEG-Y rev0, 4 ms, 1725 samples per trace). The archive stores them as IBM float32, but every value is an integer already clipped to int16, so they are emitted exactly as native little-endian Int16. One whole seismic line per sample, all 74 conforming lines.

- Candidate id: `usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16`
- Width: int16
- Quantity: Post-stack (CDP-stacked) marine reflection-seismic trace amplitude, int16 processing-output code, trace-major (1725 samples per trace, traces in CDP order)
- Source: https://walrus.wr.usgs.gov/namss/
- Resources: https://walrus.wr.usgs.gov/namss/data/1984/namss.B-87-84-TX.mcs.airgun.zip, https://walrus.wr.usgs.gov/namss/about/
- License: US public domain (USGS NAMSS; BOEM G&G data released after the proprietary term)
- License evidence: https://walrus.wr.usgs.gov/namss/about/
- License quote: Data downloaded from NAMSS are in the public domain and have no restrictions on usage or publication.
- Natural record: One complete seismic line (one Data/SEGY/<line>.segy zip member): 470-4,626 traces x 1725 int16 samples
- Estimated samples: 74
- Estimated primary values: 260,763,075
- Estimated download bytes: 700,000,000
- Estimated primary bytes: 521,526,150
- Decode path: curl range-fetches the zip central directory (offset 836,129,015, 7,025 bytes, sha256-pinned), then each Data/SEGY/*.segy member's local header and deflate stream (CRC checked). Python decodes with stdlib only: zlib raw inflate (wbits=-15). In each SEG-Y rev0 file, skip the 3200-byte EBCDIC header and the 400-byte big-endian binary header (interval 4000 us, ns 1725, format 1). Each trace is a 240-byte header plus 1725 IBM float32 words. Decode a word as sign*16^(exp-64)*frac/2^24, assert it is an integer within [-32768, 32767], and pack it as '<h'. build and verify must fail on any non-integral or out-of-range value. The decoder already exists, byte-verified, in the rejected f32 staging recipe.
- Novelty kind: new_source
- Measurement type: post_stack_reflection_seismic
- Instrument line: westerngeco_1984_marine_airgun_streamer_cdp_stack
- Archive collection: usgs_namss
- Novelty evidence: This is the explicit retry the judge set out for the rejected usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32 (attempts/20261222). That card was rejected only for hollow width; its retry condition reads 're-propose as usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16 ... all 74 conforming lines (151,167 traces, 521,526,150 bytes) ... pass 16-bit novelty and Strict v2'. No NAMSS, airgun or post-stack exploration-seismic family exists locally or downstream at any width. novelty.py --terms namss airgun 'cdp stack' only hits the rejected f32 entry. --type post_stack_reflection_seismic --archive usgs_namss gives 0/0. The nearest type is subbottom_reflection_trace (CHIRP only: zenodo_leconte_chirp_segy_f32 and usgs_cmgds chirp envelope i16).
- Homogeneity: One survey, contractor, processing flow, acquisition and product (1984 WesternGeco 120-fold CDP stack, 4 ms, 1725 samples, int16-clipped). Lines differ only in length. Do not mix other NAMSS surveys, which use different formats and processing. One series.
- Risks: (1) This is dense, high-entropy i16: 22.6k-30.5k distinct values per line, about 13.2 bits order-0. Some dense i16 waveforms collided under Strict v2. The f32 build was STRONG (fdist 0.543), but the 16-bit gate is the real test. Lateral trace coherence (lag 1725) is distinctive. (2) Expect about 650-750 MB of range requests for 74 lines (55 lines were 477.9 MB); the full zip is 836 MB. (3) Fix the README trace range (W-BG-059 has 4,626 traces). (4) The about page returns 403 to WebFetch; the judge confirmed the quote with curl on 2026-12-22.
- Probe evidence: 2026-12-23: a one-byte range GET with -L on the zip returned 206 (1 byte). HEAD gave content-length 836,136,062 and last-modified 2016-03-31, unchanged. The judge evidence (attempts/20261222_rejected_usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32.md) shows: all 198,426,750 values integral and within int16; 366 at -32768 and 359 at +32767 (int16 clip); every float32 word has low byte 0x00; zero fraction 0.7-2.4%; all 115,030 traces distinct; verify byte-identical to an independent IBM decode.

Proposed by the autocollect scout on 2026-12-23 (transcript `.data/pipeline/logs/scout_16bit/scout.20261223_023738_687941.jsonl`).
