# USGS NAMSS B-87-84-TX CDP-stack amplitude int16 development

## Outcome

Accepted `usgs_namss_boem_b8784tx_cdp_stack_amplitude_i16`. It holds the post-stack marine reflection-seismic sections of the 1984 WesternGeco survey B-87-84-TX (W-BG / W-T lines, Galveston/Brazos area, offshore Texas). BOEM acquired the survey and released it after the 25-year proprietary term through the USGS National Archive of Marine Seismic Surveys (NAMSS).

This is the retry that the 2026-12-22 judge set when rejecting `usgs_namss_boem_b8784tx_cdp_stack_amplitude_f32` for hollow width. The archive stores the amplitudes as IBM float32, but every value is an integer clipped to int16, so the honest width is 16 bits. All four retry conditions are met:

1. build and verify fail on any non-integral or out-of-range value;
2. all 74 conforming lines are taken;
3. the README range is fixed (449–4,626 traces);
4. 16-bit novelty and Strict v2 pass.

The family is a new source and a new measurement type (`post_stack_reflection_seismic`) inside the known reflection-trace modality. The only existing reflection-trace families are CHIRP sub-bottom recipes (`usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16`, `zenodo_leconte_chirp_segy_f32`).

## Source and rights

- Source: https://walrus.wr.usgs.gov/namss/data/1984/namss.B-87-84-TX.mcs.airgun.zip
  - 836,136,062 bytes, Last-Modified 2016-03-31.
  - The HEAD size is pinned, and the central directory plus EOCD (7,047 bytes) is pinned by sha256 `115114d9…cb48`.
  - The per-member CRC32, offsets, sizes and trace counts are pinned in `members.tsv`.
- Access: anonymous HTTP range requests only, 629.8 MB in total:
  - a 16 KiB head of each of the 96 SEG-Y members;
  - the raw deflate streams of the 74 conforming members, 628,194,886 bytes.
- License: U.S. public domain. The NAMSS About page says: "According to the Code of Federal Regulations (30 CFR Parts 551 and 580), G&G data can be released after the proprietary term of 25 years from the issuance of the G&G permit. Data downloaded from NAMSS are in the public domain and have no restrictions on usage or publication."
  - The survey page confirms BOEM acquisition, the 25-year release term, data class Stack, and SEG-Y format.
  - download.sh re-fetches the About page and fails if the sentence is missing. It checks the phrase rather than a sha256 because the page embeds a per-request Cloudflare script.
- No personal data. The trace headers, which hold shot/CDP numbers and coordinates, are not emitted.

## Shape and conversion

- Natural record: one complete seismic line, that is, one `Data/SEGY/<line>.segy` member. Each sample is a 2D section `[CDP trace, 1725 two-way-time samples at 4 ms]`, trace-major, little-endian int16.
- Selection is by SEG-Y binary header, (format, ns, dt, sorting, fold) = (1, 1725, 4000 µs, 4, 120), and gives 74 lines. The 22 excluded members are logged: 7 fold-24 lines and 15 fold-120 lines with ns 1723/1700/1697. download.sh fails unless the header-selected set equals `members.tsv` exactly.
- For each line, the build:
  - inflates the stream (wbits −15), checking length and CRC32;
  - checks ns and dt in every trace header;
  - drops the 3,600-byte file header and every 240-byte trace header;
  - decodes each big-endian IBM word in exact integer arithmetic, and hard-fails if the result is non-integral or outside [−32768, 32767].
- Why int16 is lossless:
  - 0 non-integral values;
  - 436 values at −32768 and 447 at +32767, against 0 at −32767, which is the asymmetric two's-complement clip;
  - 0 non-normalized IBM words, and 0 words with a non-zero low byte.
- The values are the contractor's gained processing-output amplitude codes, not calibrated physical units. The manifest states this.

## Accepted output

- Samples (lines): 74
- Traces: 151,167
- Primary values: 260,763,075
- Primary bytes: 521,526,150
- Smallest line: 449 traces (W-BG-043AA, 774,525 values)
- Median line: 1,777 traces (3,065,325 values)
- Largest line: 4,626 traces (W-BG-059, 7,979,850 values)
- Distinct values per line: 17,099–30,554
- Zero fraction per line: 0.67–2.58%
- All-zero traces: 0
- Exact duplicate traces across lines: 0
- Strict v2 (16-bit): OK
  - best_bf 1.243, top op `zl.sparse_num`, gap_pct −1.18
  - nearest is `musopen_chopin_solo_piano_pcm_i16`: fdist 0.135, d_bf 0.176, c_top3 0.188, so not a clone
  - no redundant series, sibling clones, fill warnings or interleave warnings

## Judge checks

- **Gate:** `gate.py` PASS with no warnings.
- **verify.sh:** I re-ran it myself. Exit 0 in 41 s, 74 "ok" lines, 0 non-canonical words, 0 duplicate traces, totals equal to the manifest. The verifier does not import the build code. It re-encodes each stored int16 to its normalized IBM word and byte-compares it with the source.
- **Bytes**, stdlib `array`/`struct` on five lines (W-BG-059, 043AA, W-T-39A_C, 069, 120):
  - mean about 0, SD about 2,440–2,745, 49% odd values (LSB used);
  - flat RMS over 0.6 s windows (gained output);
  - zeros concentrated in the first 100 samples (mute);
  - time lag-1 correlation 0.71–0.74, adjacent-trace correlation 0.67–0.89.
- **Scale across all 74 lines:** SD 2,405–3,101 (median 2,570), and p99.9 |x| 8,888–14,862. One scale.
- **Segment overlap:** a 1024-bit sign-signature best-match search on 8 suffixed segment pairs (043A/043A_B/043AA, 055/055A/055_B, W-T-45/45A_B, 110/110A_C, 120/120A, 100/100A).
  - Best cross-line agreement was 0.585–0.670, against 0.73–0.89 for adjacent traces inside a line.
  - No trace exceeded 0.75. There are no overlaps and no re-stacked copies.
- **Rights:** I fetched the NAMSS About and survey pages with curl and confirmed the public-domain sentence. The first try was a transient 522; the retry returned 200 and matched the copy download.sh saved.
- **Credentials and build inputs:** no credential patterns in any script. build and verify make no network calls and read only `.data/downloads/<id>/` and `members.tsv`.
- **Novelty:**
  - `novelty.py --url` crashes on an unrelated malformed corpus URL ("Invalid IPv6 URL"). That is a tooling bug, so I grepped manifests for `walrus.wr.usgs.gov` by hand: no hits outside this recipe and the NAMSS cards.
  - `--terms` hits only this recipe and the rejected f32 entry. `--type/--instrument/--archive` gives 0/0/0.
  - The 16-bit downstream families include no seismic material.
