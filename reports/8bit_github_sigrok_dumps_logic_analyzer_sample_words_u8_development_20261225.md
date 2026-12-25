# sigrok-dumps logic-analyzer sample words (uint8) development

## Outcome

Accepted `github_sigrok_dumps_logic_analyzer_sample_words_u8` after one repair cycle.

This is the first logic-analyzer family in the corpus. A logic analyzer samples several digital inputs on a uniform clock, thresholds each one to a logic level, and stores the levels packed in one word per tick. libsigrok's srzip format at `unitsize = 1` stores exactly one byte per tick, and bit k holds the level of probe k+1. Protocol decoders work from this word, so it is the primary measurement of the instrument, not an auxiliary flag layer.

No local, staging, registry or downstream family holds this material. The closest relatives are:
- `uci_metropt3_digital_states_u8`: binary equipment flags from a telemetry table at 1 Hz, already split per channel;
- the analog `oscilloscope_trace` families.

Strict v2 measured the family as novel, with verdict OK.

The repair cycle fixed two problems found in the first build:
1. **Provenance.** Seven kept captures were not instrument measurements: synthetic Gray-code captures, demo-driver output, a simulated SD-card capture, and an ejtag file whose word changes on every sample. A documented `PROVENANCE_EXCLUDED` list now drops them, and verify fails if any of them is emitted.
2. **Near-idle captures.** The top-word cutoff was tightened from 0.999 to 0.99, which removes captures holding only tens to a few thousand transitions over up to 4 M samples.

## Source and rights

- Source: `sigrokproject/sigrok-dumps` (GitHub mirror of git://sigrok.org/sigrok-dumps), commit `0ad13477abc959d37fc9a5acbd23901c371c9c76` (2024-10-07)
- Download: codeload tarball, 80,061,647 B, sha256 `a440c854…29ce`. GitHub does not guarantee stable gzip bytes, so the content is pinned instead by:
  - the tar pax comment, which must equal the commit;
  - 1,018 git blob SHA-1s in `sources.tsv`.
- Licence: the top-level README says "Unless noted otherwise, all dump files are hereby released into the public domain by their authors." `download.sh` re-checks this sentence. The README sha256 `a8d7af65…94b9` matches the manifest.
- Licence-noted exclusions:
  - `jtag/olimex_stm32-h103/`: GPL-3.0+ firmware is clocked over the captured bus;
  - `mcs48/hp3478a/`: the capture reconstructs a proprietary ROM.

  `lpc/vultureprog` and `sdcard/spi_mode/write_single_block` restate public domain.

## Shape and conversion

- **Natural record.** One complete `.sr` capture session.
- **Conversion.** Each `.sr` is a ZIP. The recipe:
  - parses its INI `metadata`;
  - requires exactly one `[device 1]` with `capturefile=logic-1`, `unitsize=1` and 1 to 8 total probes;
  - concatenates `logic-1` or `logic-1-1..N` in integer order (ZIP CRC-checked);
  - writes the bytes unchanged as uint8.

  Unitsize-2 (16-channel), analog-only and multi-device captures are skipped, not widened. Analog members of mixed captures are ignored.
- **Selection.** Whole captures only:
  - length between 1,000 and 4,194,304 words;
  - top word below 0.99 of samples, and at least 3 distinct words;
  - outside the licence and provenance exclusions;
  - not an exact duplicate (first in sorted path order wins);
  - not a contiguous sub-range of a longer kept capture in the same directory.
- **Provenance exclusions** (24 captures): `graycode/synthetic/`, `misc/demo/`, `aud/audgen-*`, `uart/midi/artifically_generated/`, `sdcard/.../data_transfer_complete_simulated.sr`, `jtag/ejtag/`.

## Accepted output

- `.sr` files validated: 1,018
- Exclusions:

  | Status | Captures |
  |---|---|
  | over_cap | 363 |
  | regime | 191 |
  | too_short | 97 |
  | degenerate_top_share | 73 |
  | degenerate_distinct | 72 |
  | synthetic_or_simulated | 24 |
  | license_excluded | 10 |
  | subrange_of_kept | 5 |
  | duplicate_stream | 2 |

- Primary samples: 181 (series `logic_sample_word_u8`, uint8)
- Primary values and bytes: 128,573,212
- Sample size: minimum 1,000, median 426,371, maximum 4,179,968 values
- Sample rates: 20 kHz to 1 GHz (one capture carries no samplerate)
- Enabled probes: 1:1, 2:51, 3:15, 4:11, 5:2, 6:15, 7:2, 8:84
- Directories: 28, the largest being i2c 42, spi 24, dmx512 16, rfid 15 and caliper 14
- Top-word share: median 0.60, maximum 0.98997. 58 captures (39.4% of bytes) are at 0.80 or above, and 11 (9.4% of bytes) at 0.95 or above.
- Aggregate decoded SHA-256 (samples concatenated in sorted path order): `5ec058a474f27133879e6b0fb133db98367e31322cc6f11fbc836bd4f0ea4966`
- Strict v2: OK. best_bf 161.4, top operation `zl.range_pack`, gap −2.16%. The nearest family is the ALS60 lidar AGC (fdist 0.3446, d_bf 3.22, c_top3 3.22); no series is redundant and no siblings are clones.
- Fill warning (mode_share 0.87 on the sampled files): this follows from the source. Buses idle between transactions, and the near-idle tail above 0.99 was removed in repair.

## Judge checks

- `gate.py` passed with no warnings. I re-ran `verify.sh` from `/tmp/autocollect/<id>/` and it passed (181 samples, 128,573,212 B). `verify_sigrok.py` uses its own srzip reader, re-derives the selection, including both exclusion lists and the 0.99 rule, and checks every sample byte for byte.
- An independent stdlib `zipfile` decode of three captures matched the emitted samples exactly:
  - `mouse_sensors/agilent_hdns_2000/agilent_hdns_2000_move_mouse_fast.sr` (srzip v1, bare `logic-1`);
  - `swd/stlinkv2_win_utility/stm32f429zit6_core_step.sr` (4 chunks);
  - `lpc/power9/power9_lpc_io_write.sr` (1 GHz).
- Byte sweep of all 181 samples:
  - every capture toggles at least 2 bits;
  - the highest change rate is 0.431, so there are no event-list captures;
  - zlib ratio ranges from 7.4 to 1002;
  - the 11 captures with values above their declared probe count have unused inputs held high, stored as recorded.
- Run-structure inspection of the outlier captures (quadrature mouse, 6 MHz signature clock with sample jitter, UART bursts) confirmed real hardware.
- My own grep of every README in the pinned tarball found no undisclosed simulated or generated capture among the kept ones:
  - the generated seven_segment and nrf24l01-test files are under 1,000 words;
  - the nes_gamepad and lin generated files are unitsize 2;
  - nrf24l01 rx/tx are documented channel subsets of a real fx2lafw capture.
- Licence: I read the top-level README in the tarball and the sub-READMEs with licence notes; only the two excluded directories note anything other than public domain. The `i2s` capture carries about 100 ms of broadcast audio on its data line, which is de minimis. There are no credentials in any script, and `build.sh` and `verify.sh` make no network calls.
- Novelty:
  - `novelty.py --terms sigrok "logic analyzer" srzip pulseview fx2lafw` matched only this candidate;
  - `--type/--instrument/--archive` returned 0/0/0;
  - `--url` crashes inside the tool, so I grepped by hand: no sigrok match in `datasets/` or `attempts/`.
