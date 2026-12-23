# CDSN STS-1V long-period vertical gain-ranged words, uint16, development

## Outcome

Accepted `earthscope_cd_cdsn_lhz_gain_ranged_words_u16` after one repair
cycle.

The family holds the native digitizer words of the China Digital Seismograph
Network (FDSN CD) long-period vertical channel. They are SEED data encoding
16, "CDSN 16-bit gain ranged":

- bits 15-14: gain code selecting x1/x4/x16/x128;
- bits 13-0: offset-binary mantissa around 8191.

Each word is stored exactly as archived, byte-swapped to little-endian
uint16.

The family is distinct from the accepted
`earthscope_dw_dwwssn_lp_seismogram_i16` (plain two's-complement DWWSSN
counts) and `earthscope_xa_apollo_pse_lunar_seismogram_i16`. Strict v2 puts
neither among the nearest families.

The repair replaced a whole-day stuck-bit test with a windowed one: a day is
skipped if any of mantissa bits 0-3 is constant within any of the 144
consecutive 600-word windows. This removed 58 further days, at WMQ and MDJ,
whose digitizer low bit was stuck for hours. One example is WMQ 1988-08-27:
it has a single odd word in 86,400.

## Source and rights

- Source: EarthScope (formerly IRIS DMC) FDSN web services, accessed
  anonymously:
  - `fdsnws-dataselect` miniSEED, one request per plan station-day,
    `nodata=404`;
  - `fdsnws-station` text channel inventory;
  - station-level StationXML.
- Plan: `plan.tsv`, 1,152 station-days, 128 per station, stratified over
  each station's STS-1V epoch.
- Pins: `pinned_mseed.tsv` pins bytes and sha256 for every plan download.
- Download: 160,681,802 bytes; 908 of the 1,152 plan days are present.
- License: U.S. Government work, public domain in the U.S.
  - The FDSN CD page says "Operated by Albuquerque Seismological
    Laboratory/USGS (ASL), United States of America", with DOI
    10.7914/SN/CD.
  - The USGS data-licensing page states that U.S. Government works are in
    the U.S. public domain ("anyone may use, copy, distribute, adapt,
    display and perform that work in the U.S. without permission") and that
    USGS-produced data use CC0.
  - The station service lists the kept stations as `.UNRESTRICTED`.
  - This is the same basis as the accepted DW recipe.
  - `download.sh` re-fetches and checks all three.
- Caveats, both disclosed:
  - The CDSN was a cooperative USGS / Chinese State Seismological Bureau
    program. No separate host-institution terms are attached to the network,
    its DOI or the distribution.
  - EarthScope announced user authentication from 2026-12-15. Anonymous
    access still worked on 2026-12-22.

## Shape and conversion

- Natural record: one complete UTC station-day of `CD.<sta>..LHZ`. That is
  exactly 86,400 words, in 43-45 midnight-aligned 4096-byte records.
- Scope: Streckeisen STS-1V epochs only, per the inventory (0.04 Hz, M,
  1 sps).
  - Kept stations: BJI, ENH, HIA, KMI, LSA, MDJ, QIZ, SSE, WMQ.
  - Excluded: the BJI STS-1V/VBB epoch (different response) and LZH
    (KS-36000 borehole sensor).
- Decode: a pure-stdlib miniSEED 2 reader returns the raw `>H` words.
  They are written `<H` with no decoding.
- Day policy: a day is skipped whole if any of these holds:
  - a record is not encoding 16;
  - the records have a gap, overlap or conflicting duplicate;
  - the day has fewer or more than 86,400 words;
  - runs of 60+ identical words cover more than 1% of it;
  - more than 5% of its words are 0xFFFF/0xC000 rails;
  - its mode word covers more than 50% of it, or it has fewer than 64
    distinct words;
  - a mantissa bit 0-3 is constant within a 600-word window;
  - the median absolute decoded step exceeds 128.
- Decoded counts, which would need int32, are used only for policy and index
  statistics.

## Accepted output

- Plan station-days: 1,152
- Skipped:

  | Reason | Days |
  |---|---|
  | No data | 244 |
  | Gap | 105 |
  | Short | 24 |
  | Long | 1 |
  | Overlap | 4 |
  | Stuck bit | 89 (WMQ 52, MDJ 31, BJI 2, HIA 2, KMI 2) |
  | Flat fill | 3 |
  | Noisy steps | 4 |
  | Format mismatch | 1 |

- Primary samples: 677

  | Station | Accepted days |
  |---|---|
  | BJI | 112 |
  | ENH | 32 |
  | HIA | 86 |
  | KMI | 107 |
  | LSA | 102 |
  | MDJ | 56 |
  | QIZ | 81 |
  | SSE | 47 |
  | WMQ | 54 |

- Accepted days: 1986-08-03 .. 2000-06-01 (STS-1V epochs 1986-2001)
- Primary values: 58,492,800; primary bytes: 116,985,600
- Every sample: 86,400 values (172,800 bytes)
- Gain-code word totals for codes 0/1/2/3: 58,219,487 / 166,262 / 55,561 /
  51,490
- Days using codes 1-3: 313. Of these, 133 use one extra code, 84 use two
  and 96 use all three.
- Rail words: 20,801 on 59 days, 9,476 of them 0xFFFF.
- Aggregate SHA-256:
  `7be069ff998bca5b4c3a8449143d840fd1152549b25f0781c06c6a2fdbebaf97`
- Strict v2: OK.
  - Own best_bf: 3.35 (`zl.delta_int`). Production gap: -6.21%.
  - Nearest family: MESSENGER GRS HPGe spectra u16, at fdist 0.279,
    d_bf 8.3%, c_top3 10.9%, with an incompatible gap. Not a clone.
  - No redundant series, sibling clones, fill or interleave warnings.

## Judge checks

- `gate.py`: PASS, no warnings.
- `verify.sh`, run by me: exit 0 in 2m10s, `verify_ok samples=677`.
- `build.sh` and `verify.sh` read only local, pinned files.
- Independent source decode: I wrote my own struct parser and ran it on 25
  random accepted days.
  - Every record: encoding 16, word order 1, 4096 bytes, 1 sps, no time
    correction.
  - First record 0.13-0.94 s after midnight.
  - Every concatenation is byte-identical to the stored sample.
- Repair check:
  - No aligned 600-word window in any of the 677 samples has a constant
    mantissa bit 0-3.
  - WMQ 1988-08-27, MDJ 1996-07-01, WMQ 1987-04-16 and WMQ 1988-06-26 are
    now logged as `stuck_bit_*`.
- Bytes:
  - All 677 sha256 values are unique.
  - On LSA 1994-10-04, gain transitions decode into continuous counts
    (median relative jump 0.39 over 3,524 transitions).
  - Per-station medians: 1,116-2,691 distinct words, decoded std 82-517
    counts, |step| 3-6 counts (median per station).
  - Every manifest and README number matches `ingest_stats.json` and the
    index.
- Residual anomalies (genuine recorder output, not fill):
  - Rail runs of 0xFFFF/0xC000 up to 338 words in calibration or
    recentering patterns, on 59 days, within the 5% cap.
  - ADC fat codes at major-carry boundaries (0x1f80, 0x1fc0, 0x1fbf) giving
    mode_fraction up to 0.43 (HIA 1991-09-10). The longest run of the mode
    word is 60 or less.
  - Three 10-15 minute stuck-LSB episodes that straddle a window boundary
    (MDJ 1994-02-02, MDJ 1994-12-23, WMQ 1991-08-31).
  - Non-rail constant-low-bit runs total about 0.05% of words. Most are
    64-count staircases next to BJI calibration events.
  - None of these justifies another repair.
- Rights: I read the local FDSN page, the USGS licensing page and the
  station XML; the quotes above come from them. No credentials, no personal
  data.
- Novelty:
  - `novelty.py --terms` matches only this candidate.
  - `--url` crashes on an existing manifest, so I grepped by hand: no other
    recipe uses network CD.
  - `--type`, `--instrument` and `--archive` return 0 matches each.
  - 16-bit seismograms already exist (DW, Apollo PSE), so this is labelled
    `new_content_same_modality`.
- Nits, not blocking:
  - The README describes the neighbour's `gap_pct` (0.96-1.46%) as "its
    compressor does better than this family's own". That number is the
    neighbour's own production gap.
  - `semantic_meaning` illustrates gain switching with the pilot day BJI
    1990-06-20, which is not in the output.
