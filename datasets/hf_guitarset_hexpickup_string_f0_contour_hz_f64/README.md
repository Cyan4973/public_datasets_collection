# GuitarSet v1.1.0: per-string f0 contours of solo acoustic guitar (float64 Hz)

Source: [jhartquist/guitarset](https://huggingface.co/datasets/jhartquist/guitarset) on Hugging Face, pinned at
commit `4aca25487bef5cb0d2c4ec146218f9145402a776`. This is a third-party Parquet repack of
**GuitarSet v1.1.0** (Xi, Bittner, Pauwels, Ye, Bello; NYU MARL; ISMIR 2018), whose original release is
Zenodo [10.5281/zenodo.3371780](https://zenodo.org/records/3371780). License: **CC BY 4.0**.

## What is collected

GuitarSet has 360 recordings of about 30 s each. Six players each play 30 lead sheets (5 styles x 3
progressions x 2 tempi), and each lead sheet is recorded twice: once as comping (`comp`) and once as soloing
(`solo`). The guitar is a standard-tuned acoustic with a hexaphonic pickup, so every string has its own audio
channel. The annotations include a per-string **pitch contour**: the fundamental frequency of every voiced
analysis frame, hop 256 samples at 44.1 kHz (about 5.805 ms).

The repack stores this contour as `f0_by_string`, a list of 6 lists of `{t, hz}` structs, one list per
string, voiced frames only. This recipe collects the `hz` leaf for **all 360 tracks**:

| series | parquet leaf | samples | values | bytes |
|---|---|---|---|---|
| `string_f0_hz_f64` (primary) | `f0_by_string.list.element.list.element.hz` | 360 | 3,214,786 | 25,718,288 |

The value and byte totals come from the footer `SizeStatistics` definition-level histograms (3,215,140 level
slots minus 354 empty string lists). The build re-derives them and verify checks them.

**One sample = one track** (one parquet row, the natural record). The hz values of strings 0..5 are
concatenated in stored order, string by string, frames in time order within each string. Values are raw
little-endian IEEE-754 float64. Tracks are not concatenated, and strings are not split into sibling series:
all six strings carry the same quantity on the same lattice. Each index row records `string_frame_counts`,
the six per-string lengths, so the string boundaries can be recovered. String boundaries show up in the data
as level jumps. Empty strings (strings not played in the track) have count 0. The index also carries
`track_id`, `player` (0-5), `style` (comp/solo), source file / row group / row, `zero_hz_count`, `min`,
`max`, `min_positive` and the sample `sha256`.

**Value lattice and width.** In the original JAMS files the f0 values are JSON reals printed with
**6 significant digits**: 4 decimals below 100 Hz, 3 decimals from 100 to 1000 Hz, 2 decimals above
(e.g. 76.8878, 106.492, 1121.61). Over the full build (3,214,786 values), 2,865,842 (89.1%) have 6 significant
digits, 294,361 (9.2%) have 5, 29,544 have 4, 9,113 have 3, 664 have 2, 244 have 1, and 15,018 are 0.0. Only
48,882 values (1.52%) are exactly representable in float32, and 15,018 of those are the zeros, which leaves
1.05% of the nonzero values. Float64 is therefore the faithful native type
(the repack's parquet DOUBLE), not a widening. Nothing is rescaled or integerized. The build records the
full significant-digit histogram in `filtered/<id>/ingest_stats.json`, and verify recomputes it.

**Zeros.** The upstream card says "voiced frames only", but the lists do contain exact 0.0 Hz values. The full
build has **15,018 of them (0.47% of values)**, all `+0.0`. They occur in 338 of the 360 tracks: the median
track has 16, and the maximum is 1,027 (4.5% of that track's values). The authoring probe had seen only 0.17%.
They are kept verbatim and counted per sample (`zero_hz_count`). No negative, `-0.0`, NaN or infinite values
exist; build and verify treat any such value as fatal (as well as values above 5,000 Hz).

**Range.** The positive values span 61.735 Hz to 3,284.25 Hz. Almost all of them sit within the guitar's
fretted range (about 82-1,200 Hz). Only 395 values (0.012%), in 7 tracks, exceed 1,400 Hz; these look like
octave/harmonic tracking errors in the upstream annotation and are kept verbatim. 354 of the 2,160 string
lists are empty.

**Not collected.** The `t` leaf is not collected: it is a scheduled frame-time lattice (multiples of the
hop), not a measurement, and fetching it would double the download. Also excluded: `notes`, `chords` and
`beats_s` (other quantities), the scalar metadata, and the four audio columns. The whole repo is
8,708,475,502 bytes, almost all of it embedded WAV audio. None of that is fetched.

## Acquisition (byte ranges only)

`resources.tsv` lists 198 byte ranges of the 18 pinned files. It was resolved by `discover.sh` /
`scripts/discover.py` from the parquet footers. Each file has 20 rows in 5 row groups of 4 rows. Per file,
the ranges are:

- the exact footer (FileMetaData + length + `PAR1`), sha256-pinned
- per row group, the `track_id` column chunk (about 110 bytes)
- per row group, the `hz` column chunk, from `min(dictionary_page_offset, data_page_offset)` to that offset
  plus `total_compressed_size` (70-335 KB)

The ranges total 14,120,268 bytes, plus the card and LICENSE (4,990 bytes). `download.sh` checks the size of
every range. It sha256-checks every footer and re-parses it, and requires the footer-derived chunk offsets,
sizes and `num_values` to equal `resources.tsv`. It then fully decodes every row group as semantic
validation. A row group that fails has its chunks deleted, so a rerun refetches them. Chunk sha256 values are
written to `downloads/<id>/chunk_sha256.tsv`. The resolve URLs embed the commit, so the LFS objects (and the
offsets) cannot drift.

## Decoding

`scripts/gsparquet.py` is a pure-stdlib Parquet column-chunk reader. ZSTD pages are decoded with the system
`zstd` CLI, since no Python dependency is available. It handles:

- the Thrift compact protocol
- leaf max repetition/definition levels derived from the nested schema (`hz`: max rep 2, max def 6)
- a PLAIN float64 dictionary page
- DATA_PAGE v1 with RLE-hybrid repetition levels (bit width 2), definition levels (bit width 3) and
  RLE_DICTIONARY indices

Rows split on rep level 0 and strings on rep level <= 1. Def 6 is a value and def 3 an empty string list;
any other def level is a null and is fatal.

Every row group must also pass these checks:

- the level-slot count equals the column `num_values`
- the rep and def histograms equal the footer `SizeStatistics` histograms
- the decoded min/max equal the footer `Statistics`
- every track has exactly 6 string lists
- every `track_id` matches the GuitarSet naming pattern and is unique

`scripts/selftest_gsparquet.py` runs before build and verify. It needs no data and covers:

- the RLE/bit-packed hybrid at bit widths 1-12
- nested `list<list<struct{hz}>>` chunks shredded by an independent reference shredder and written with a
  hand-built Thrift PageHeader, under ZSTD and UNCOMPRESSED codecs, as one or two data pages
- flat BYTE_ARRAY
- schema level derivation
- rejection of truncated chunks

During authoring, the decoder was also checked on 6 real row groups (24 tracks) from 6 different files: all
footer histogram and min/max cross-checks passed.

## Verification

`verify.sh` re-decodes every chunk and re-derives every sample, then compares:

- the sample bytes and every index field
- the totals, the zero count and the significant-digit histogram against the build stats
- the manifest `sample_count` and `total_size_bytes` against the realized output

It also checks the stored sign bits, rejects constant samples and constant string contours of 50 or more
frames, rejects any stray files in the sample directory, and enforces the acceptance floors.

## Strict v2 check (full build)

`zlsim.py gate` on all 360 built samples returned **OK**, with no redundant series. The nearest family was
`binance_spot_kline_taker_buy_base_volume_f64` (fdist 0.244, d_bf 0.32, c_top3 0.66), so it is not a clone.
Own best ratio 4.20 (top op `zl.delta_int`), production geomean 4.48, gap +7.5%. The 24-track authoring
pre-check had given the same result (fdist 0.249, own ratio 4.27).

## License and attribution

The repack card says `license: cc-by-4.0` and "License: CC-BY 4.0 (same as the upstream Zenodo distribution;
see `LICENSE`)". The repack `LICENSE` file says the dataset (audio + annotations) is a mirror of GuitarSet
v1.1.0 under CC BY 4.0. `download.sh` re-checks these statements at the pinned commit. The repack's three
errata fixes (two note-onset shifts, one duplicate note) apply only to the `notes` column; `f0_by_string` is
the upstream annotation. Zenodo returns HTTP 403 from this network, which is why the repack is used. Cite
Xi et al., ISMIR 2018, and doi:10.5281/zenodo.3371780.
