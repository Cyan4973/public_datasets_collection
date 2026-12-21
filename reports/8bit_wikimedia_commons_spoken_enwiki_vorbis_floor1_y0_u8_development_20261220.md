# Spoken English Wikipedia: Vorbis floor1 Y[0] (uint8) development

## Outcome

Accepted `wikimedia_commons_spoken_enwiki_vorbis_floor1_y0_u8`.

Each sample is the per-packet sequence of channel-0 Vorbis I floor1 Y[0] codes from one complete Spoken English Wikipedia article recording on Wikimedia Commons. Y[0] is the encoder's quantized log-amplitude of the spectral-envelope curve at the lowest frequency post (X = 0) of each MDCT block. It sits on the 7-bit lattice of floor1 multiplier 2.

This is the second family of lossy audio codec side information from read speech. The first is `internetarchive_librivox_mp3_granule_global_gain_u8`. This one differs in codec (Vorbis rather than MPEG-2 Layer III), in parameter (a spectral-floor post rather than the quantizer step exponent) and in archive. The novelty kind is therefore `new_quantity`.

## Source and rights

- **Source:** the files of `Category:Spoken_English_Wikipedia` on Wikimedia Commons, fetched as original Ogg files from `upload.wikimedia.org` (not transcodes).
- **Discovery (`discover.sh`, 2026-12-20):**
  - The category holds 2,719 files, 2,641 of them `application/ogg`.
  - An API pre-filter keeps allowed licenses, a single Vorbis stream, mono, 44,100 Hz and vendor `Xiph.Org libVorbis I *`. That leaves 1,505 candidates.
  - A 16 KiB prefix parse of each candidate drops 508 files that define a multiplier-4 floor and 46 files with multiple logical streams. That leaves 951 eligible files (10.48 GB).
  - Every 7th file in title order gives 136 files.
  - `File:Hugo "Hurley" Reyes.ogg` is dropped. Its SHA-1 matches the API, but the Commons original itself fails the Ogg CRC on page 547, and ffmpeg agrees. That leaves 135 pinned files.
- **Pinning:** `sources.tsv` pins page id, URL, size, SHA-1, license short name and URL, Artist, vendor, nominal bitrate and blocksizes for each file.
- **Download:** 1,479,919,952 bytes (driver cap 5 GB). `download.sh` re-queries the Commons API for every pinned page id and aborts on any change in license, SHA-1 or size. It verifies size and SHA-1 of every file and parses the Vorbis headers: mono, 44.1 kHz, the pinned vendor, and floor1 multiplier 2 for channel 0 in every mode.
- **License:** per file, from Commons extmetadata. The 130 emitted samples are CC BY-SA 3.0 (106), CC BY-SA 4.0 (11), CC BY 3.0 (4), CC BY-SA 2.5 (3), CC0 (3) and Public domain (3). GFDL-only, CC BY 1.0/2.0 uk, CC BY-SA 1.0 and unknown licenses were excluded. Artist and license URL are kept for attribution and ShareAlike.

## Shape and conversion

- **Natural record:** one complete article recording (one Commons Ogg file) gives one sample, covering every audio packet in coded order, priming and flush packets included.
- **Decode (pure stdlib, `scripts/vorbis_floor1.py`):**
  - Ogg pages: CRC, single serial, contiguous sequence numbers, BOS/EOS, continuation flags, and packets that span pages.
  - Identification and comment headers.
  - A full structural walk of the setup header: codebooks with ordered, sparse and dense lengths and lookup types 0/1/2, time placeholders, floors 0/1, residues 0/1/2 with cascades, mappings and modes. The walk must end exactly at the framing bit.
  - Per audio packet: the type bit, the mode number in ilog(modes-1) bits, the window flags for long blocks, then the channel-0 floor (mapping `mux[0]` selects the submap, which selects the floor). The reader takes the floor1 nonzero bit, then Y[0] as 7 raw bits.
  - There is no Huffman, residue or MDCT decoding and no rescaling.
- **Sentinel:** 255 replaces Y[0] when the nonzero bit is 0 (floor unused, a digitally silent block). The field is absent from the bitstream then, and the value cannot collide with real codes, which are 0..127.
- **Exclusion rule (same in build and verify):** a file is dropped if it has fewer than 1000 packets or one value fills at least 50% of packets. Five files were dropped, all dominated by 255 (50.3-74.5% silence) and listed in `build_stats.json`.
- **Packets:** 6,215,157 short-block (256) and 4,673,488 long-block (2048), about 81 packets per second on average.

## Accepted output

- Primary samples: 130, one series `vorbis_floor1_y0_u8`, raw uint8.
- Primary values and bytes: 10,888,645 / 10,888,645.
- Sample size: minimum 1,486, median 42,391, maximum 460,475 values.
- Value range: 0-105 (105 distinct codes), unimodal with its peak at 70-72, plus 255 at 42,202 values (0.39%).
  - 81 of the 130 samples have no sentinel. The largest share in any sample is 6.2%.
- Encoders: libVorbis 20040629 (51), 20070622 (28), 20020717 (25), 20120203 (10), 20200704 (10), 20050304 (3), 20150105 (3).
- Nominal bitrates: 96 kbps (103), 240 kbps (14), 86 kbps (8), others 110-192 kbps.
- Aggregate SHA-256, computed over the concatenated per-sample sha256 values sorted by sample_path: `6ce49bbe0734097e699858b5db8167faf0bc46560cbb3644c999bd065ddd581f`.
- Strict v2: OK.
  - Nearest family: `local:ooi_ce02shbp_vel3d_adv_amplitude_correlation_u8` at fdist 0.185 (d_bf 0.0965, c_top3 0.0966).
  - This family: best_bf 1.68 (`zl.delta_int`), gap -0.1%, mode share 0.137.
  - No redundant, sibling, fill or interleave flags.

## Judge checks

- **`gate.py`:** PASS with no warnings.
- **`verify.sh`:** run by the judge, exit 0. It passed the self-test, the independent re-extraction of all 135 files with `verify_reader.py` (no shared code), byte equality on all 130 samples, index/manifest consistency, the degeneracy checks and the floors.
- **Spec audit:** the judge checked the audio-packet path (mode bits, window flags, mux[0] → submap floor, nonzero bit, ilog(range-1) bits) and the setup-header field order and widths against the Vorbis I specification, sections 3.2.1, 4.2.4, 4.3.1, 7.2.2, 7.2.3 and 8.6.1. Both readers agree with the spec.
- **External semantic validation:** the judge decoded 3 files with ffmpeg (encoders 2002 and 2004) and computed block energies from the cumulative block centres.
  - At zero shift, Y[0] correlates with block energy at 0.78-0.87. At ±1024 samples the correlation falls to 0.54-0.76.
  - The slope is 0.7-1.3 dB per code, against a nominal ~1.1 dB.
  - Sentinel blocks have near-zero mean-square energy (digital silence).
  - Cumulative block positions predict the decoded PCM length within 0.02%.
- **Value statistics:**
  - Per sample: H0 3.92-5.85 bits, 32 or more distinct codes, top-value share at most 15.4%.
  - Lag-1 autocorrelation has a median of 0.83 (range 0.51-0.92). A misaligned field would not produce this.
  - Repeats of the predecessor: 5.7-20.5% (median 8%).
  - The only aligned 64-byte window shared across samples is an all-255 run, so there are no near-duplicates.
- **Homogeneity:**
  - Short and long blocks share the lattice. Long blocks show encoder noise-floor peaks at 45/46/48.
  - The short-minus-long mean offset varies by file (-2.7 to +17), so there is no fixed two-regime interleave.
  - Per-vendor and per-bitrate means overlap within the spread across files.
- **Rights:** the driver-fetched API JSONs match `sources.tsv` for all 135 files (license and SHA-1, 0 mismatches). A live judge probe confirmed CC BY-SA 3.0 (attribution required) and Public domain (`Copyrighted: False`) on sample files. No credentials appear in any script.
- **Novelty:**
  - `novelty.py --url` crashed on an unrelated malformed corpus URL, so the judge used `--terms` and a manual grep of `datasets/`, `attempts/`, the ledger and the audit.
  - No Vorbis or Spoken Wikipedia material exists locally, in the registry, the ledger or downstream. The only Commons-hosted recipe is Blender video planes.
  - `--type`, `--instrument` and `--archive` each return 0 matches.
- **Volume:** the about 1:136 extraction ratio is accepted. The field is spread through every packet, the kept signal of 10.9 MB is substantial, and the stride-7 subset of a 10.5 GB population stays well under the cap.
- **Documentation nits, not affecting bytes:**
  - The README bitrate counts (96 kbps 104, 86 kbps 13) refer to the 136-file stride subset. The emitted samples have 103 and 8.
  - `build_stats` reports the upper median (42,408).
