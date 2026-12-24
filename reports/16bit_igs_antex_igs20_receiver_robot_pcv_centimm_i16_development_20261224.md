# IGS20 ANTEX receiver-antenna PCV int16 development

## Outcome

Accepted `igs_antex_igs20_receiver_robot_pcv_centimm_i16`. The recipe holds the azimuth- and zenith-dependent phase-centre variation (PCV) grids of every unique absolute robot-calibrated (`METH ROBOT`) GNSS receiver antenna/radome entry in the official IGS20 antenna model. Values are int16 centi-millimetres.

This is a new quantity in the GNSS domain. The corpus already has GNSS observables (carrier phase, Doppler, SNR, receive time) and products (broadcast ephemeris, satellite clock, ZTD, VTEC, station displacement). None of those is an instrument-calibration grid. No accepted recipe reads `files.igs.org/pub/station` or any `.atx` file.

The recipe went through two repair cycles:
1. Within each entry, blocks republished under other system codes were byte-identical copies of the same calibration (45% of the original payload). They are now dropped.
2. A text-only repair now credits all five calibrating agencies, not Geo++ GmbH alone.

## Source and rights

- Source: IGS Central Bureau `https://files.igs.org/pub/station/general/igs20_2447.atx.gz` (GPS week 2447). `download.sh` falls back to `pcv_archive/` once the week is superseded.
- File: 7,795,721 bytes compressed, SHA-256 `029c63c947218a6239c5006369dfea1d0407f4a6965ee5d3bb2d928a9f0b7e15`. Header: ANTEX 1.4, `PCV TYPE / REFANT A`.
- License: IGS Data and Product Disclaimer and Terms of Use (2020-08-05), PDF SHA-256 `7b4e253c...8226`. That is the same pinned document used by four accepted IGS recipes. It reads: "openly available for use without restriction ... free of cost or obligation", for scientific, educational and commercial users, with attribution to providers required.
- Attribution: the IGS Antenna Working Group, plus the calibrating agencies recorded per entry in `METH / BY / # / DATE`:
  - Geo++ GmbH
  - Geoscience Australia
  - IfE (Leibniz Universität Hannover)
  - SenStadt Berlin
  - NGS

## Shape and conversion

- **Natural record.** One receiver-antenna entry (`START OF ANTENNA`..`END OF ANTENNA`).
- **Selection.** Selected entries meet all of these conditions:
  - receiver entry: the TYPE / SERIAL NO serial field is blank, so satellite entries drop out
  - `METH ROBOT`
  - `DAZI 5.0`
  - `ZEN 0/90/5`
- **Excluded.** FIELD (80), COPIED (37), CONVERTED (14) and CHAMBER (7) entries.
- **Inside each entry.**
  - Each frequency block contributes 73 azimuth rows (0..360 by 5) × 19 zenith values (0..90 by 5).
  - Each F8.2 mm field is converted exactly from its decimal text to integer centi-mm and packed as little-endian int16.
  - NOAZI rows, NORTH/EAST/UP offsets and RMS blocks are excluded.
- **Deduplication.**
  - A block that repeats an earlier block of the same entry is dropped: 1,586 blocks. ANTEX republishes one calibration under several system codes, e.g. `G01 E01 J01 S01 C01`. The code groups are kept in the index field `frequency_groups`.
  - An entry whose deduplicated payload is byte-identical to an earlier entry is then dropped: 41 rebranded antennas, listed in `filtered/<id>/duplicate_entries.tsv`.
- **Sample shape.** `[n_distinct_blocks, 73, 19]`.

## Accepted output

- ANTEX entries parsed: 936 (424 satellite, 512 receiver)
- ROBOT/5°/0-90 receiver entries selected: 374
- Duplicate entries dropped: 41
- Primary samples: 333
- Agencies of the kept entries: Geo++ GmbH 315, Geoscience Australia 8, IfE Hannover 7, SenStadt Berlin 2, NGS 1
- Distinct calibration blocks: 1,925
- Primary values: 2,669,975
- Primary bytes: 5,339,950
- Minimum / median / maximum sample size: 1,387 / 5,548 / 13,870 values
- Value range: -2085..3055 centi-mm, 3,493 distinct values
- Calibration dates: 2003–2026
- Aggregate decoded SHA-256 (samples concatenated in index order): `40597873f81578985753ed21519f5d759a277f52939f22b1d855252736854497`
- Strict v2: OK. best_bf 2.113 (zl.sparse_num), gap -3.41%. Nearest family is GHCN tavg: fdist 0.295, d_bf 0.113, c_top3 0.131.

## Judge checks

- **Gate.** `gate.py` passes with no warnings.
- **verify.sh.** I ran it myself and it passed. It re-derives every sample with an independent regex and Decimal parser, compares them byte for byte, and checks the index fields, the `frequency_groups`, the agency for each entry and in total, and that no sample is degenerate.
- **Independent re-parse.** My own float-based token parser, run under `/tmp/autocollect/`, rebuilt 14 samples from the raw ANTEX text: 12 random, plus the first and last, including a Geoscience Australia entry. All 14 match byte for byte. Their type, radome and agency match the index.
- **Value distribution.** p1 -887, p50 -45, p99 1025. 50.5% of values have |v|>127, so int16 is the honest width.
- **Native conventions, not fill.**
  - Zeros (5.6%) occur only at zenith 0, which is the native PCV convention; no zenith-0 value is non-zero.
  - In all 1,925 blocks the 360-degree row repeats the 0-degree row, as ANTEX publishes it.
- **Duplicates.**
  - No block is identical to any other block anywhere in the corpus.
  - The closest pair of samples differs by 5.13 centi-mm per value on average.
  - The ranges of the non-Geo++ subsets are comparable to the Geo++ ones, so they belong to one regime.
- **Pinned files.** The three local downloads match their pinned SHA-256 values. build.sh reads only the local pinned file, and no recipe script uses the network.
- **License text.** I read the Terms PDF text by decoding its zlib streams. The same PDF hash appears in four accepted IGS manifests.
- **Novelty.**
  - `novelty.py --terms` (ANTEX, phase center/centre, antenna calibration, PCV, igs20.atx) has no hits outside this candidate.
  - `--type/--instrument/--archive` return 0/0/0.
  - `--url` crashes on a bracketed URL in another recipe (a known tool bug), so I grepped `datasets/` for the source host instead.
- **Cycle-2 repair.** Every instructed text change (manifest items a–f, README, build.sh comment, verifier agency check) is present. The payload totals are unchanged.
- **Caveats.** These remain and are acceptable:
  - Distinct blocks of one antenna (e.g. L1 vs L2) are often similar in shape.
  - Close but not identical radome variants are kept.
  - The scope is one weekly snapshot (5.3 MB), which is the full coherent population.
