# usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16

Chirp sub-bottom profiler traces from USGS cruise ORGN00005 (field activity
2000-005-FA), 15 February to 2 March 2000, over the Madison-Swanson and
Steamboat Lumps Marine Protected Areas on the Florida shelf edge, NE Gulf of
Mexico. The recipe takes **20 complete SEG-Y line files** and emits each one
as a little-endian `int16` array of shape `[traces, ns]`. The values are the
native SEG-Y format-3 samples with only the byte order reversed.

- Source: Capone, M.K., Swift, B.A., and Scanlon, K.M., 2002, *Archive of
  chirp subbottom data collected during USGS cruise ORGN00005, northeastern
  Gulf of Mexico, 15 February-2 March 2000*, USGS Open-File Report 2002-45,
  <https://doi.org/10.3133/ofr0245>. The files are served individually from
  <https://cmgds.marine.usgs.gov/data/2000_005_FA/>. The OFR HTML
  documentation is at
  <https://woodshole.er.usgs.gov/openfile/of2002-045/htmldocs/intro.htm>.
- License: U.S. Government public domain (a USGS work). The OFR FGDC metadata
  (`metadata.txt`, pinned by SHA-256 and re-checked by `download.sh`) says
  "The U.S. Geological Survey must be referenced as the originator of this
  dataset … Use_Constraints: none". The 2016 data release for the same field
  activity (doi:10.5066/F7JD4TVC) says "Public domain data from the U.S.
  Government are freely redistributable with proper metadata and source
  attribution."

## Material

- **Instrument:** Datasonics (later Benthos) SIS-1000 towfish, using its chirp
  sub-bottom channel: 2–7 kHz swept FM with matched-filter FFT processing.
  The data were logged by a Triton-Elics ISIS system in QMIPS format.
- **Conversion to SEG-Y:** USGS's QMIPSTOSEGY wrote the subbottom channel as
  16-bit int SEG-Y (format code 3, sample interval 263 µs). Each trace was
  padded with zero samples to correct for towfish depth.
- **Envelope samples:** The OFR says the samples are "instantaneous amplitude
  or envelope detected and therefore all of the amplitudes are positive
  (though not simply rectified)".

Every EBCDIC header reads `INSTRUMENT: Triton MODEL ISIS`,
`ACOUSTIC SOURCE: SIS-1000`, `RECORDING FORMAT 3`, and
`SAMPLE CODE: Short Integers`.

**Trace structure.** In 2 MB prefix probes of four selected lines, every trace
has exactly 1,024 non-zero samples. First comes zero padding of 0–480 samples,
set by towfish depth. Next is the seafloor return, which peaks around
15,000–27,000 counts. A decaying tail of sediment reflectors follows, and
zero padding fills out the trace to ns. In the full build, exact zeros are
21.1–34.6% of values per sample and 29.2% of all 337,223,309 values. Every
sample has 15,793–33,056 distinct values. 19 of the 20 maxima are above
26,000, and l31f1 reaches 32,767, so the strongest seafloor returns reach the
top of the int16 range.

**Negative values.** Negative words are 0.080% of all values, 0–0.24% per
sample. l120f1 has none. A pass over every negative word in the built output
shows two kinds:

1. **Isolated marks, almost all of them.** These are single negative words,
   typically −5,000 to −29,000, with small or zero neighbours (below 3,000) on
   both sides. They occur in 30–94% of the traces of 11 lines (l12, l18, l21,
   l28, l31, l38, l50, l73, l105, l128, and partly l77/l95). Within a trace
   they recur every 125 samples or at multiples of that (249/250, 373, …).
   They look like range or scale marks inserted by the acquisition system,
   but the OFR does not document them.
2. **Wrapped peaks, rare.** These are a few to about 100 words per line, near
   −29,000 to −32,700, next to peak values above 20,000. They are most likely
   envelope peaks above 32,767 that wrapped in the int16 field (QMIPSTOSEGY
   declares "Short Integers"). Lines without marks (l5, l52, l56, l65, l83,
   l110) show only this kind, with 1–69 words each.

Both kinds are kept verbatim. The samples are not reinterpreted as u16:
format code 3 is signed, and reading the marks as u16 would not remove them
either. The index reports the zero and negative fractions per sample, and
`build_stats.json` reports them in total.

**What is excluded.** The 3,600-byte file headers and the 240-byte trace
headers are not emitted. Trace headers hold shot numbers, times, UTM shot
navigation, and fish depth.

## Population and selection

The directory holds 152 `.segy` files named `2000_005_FA-l<line>f<part>.segy`.
They total 6.1 GB, with a median of 47 MB. ISIS starts a new file part after
16,384 traces, so long lines have `f2`… parts. `inventory.tsv` comes from
3,840-byte range GETs of every file (reproduce with `discover.sh`). All 152
files have format 3, 263 µs, the Triton/SIS-1000 text, a first trace whose ns
matches the binary header, and a size consumed exactly by
`3600 + N·(240 + 2·ns)`.

`scripts/select_lines.py` sorts the files by (line, part) and splits them
into 20 contiguous strata. In each stratum it keeps the file of at least
10 MB whose size is closest to 20 MB. The selection therefore spans the whole
survey: lines 4–128, survey days 048–061, ns 1297–1565, and 3,686–16,444
traces per file. It favours median-or-smaller files, which keeps the primary
output at 674 MB. The result is `sources.tsv`, which pins name, size, ns,
trace count, Apache ETag, and Last-Modified.

| | |
|---|---|
| samples | 20 (one per SEG-Y file) |
| values | 337,223,309 |
| primary bytes | 674,446,618 |
| median sample | between 18,972,170 (l105f1, 12,665 × 1,498) and 20,026,836 values (l77f1, 13,869 × 1,444) |
| smallest sample | 5,496,535 values (l110f1, 4,015 × 1,369) |
| download | 730,482,450 bytes (20 files + 11 KB metadata) |

## Scripts

- `download.sh` works in two steps:
  - It fetches and checks the OFR metadata (SHA-256 plus the rights and
    lineage phrases).
  - It then fetches each pinned file with resumable curl
    (`--continue-at - --speed-limit 1024 --speed-time 120`, no `--max-time`).
    Each file must match the pinned ETag and size and pass full SEG-Y
    validation through `scripts/segy_chirp.py check-segy`, which checks
    instrument text, interval, format, extended headers, every trace header's
    ns and dt, exact consumption, and trace count.

  The script writes `SHA256SUMS`. The `sha256` column of `sources.tsv` was
  pinned from the first verified download (2026-12-20), and download, build,
  and verify all enforce it.

## Similarity check (Strict v2, measured after build)

`tools/autocollect/strict_v2.py gate` gave a `STRONG` verdict, with no
redundant series, no sibling clones, and no fill or interleave warnings. The
best ratio is 2.47 (`zl.sparse_num`). The nearest neighbour is
`bia_sbiad2418_falcon_flim_lifetime_u16`, at fdist 0.415 (threshold 0.15).
Next come the TCIA RT-dose grid (0.488) and the ADSC diffraction frames
(0.587). Neither `usgs_grandbay_klein3900_sidescan_xtf_u16` nor the OOI AZFP
echo counts is among the 10 nearest, so both are above fdist 0.69. The only
other chirp SEG-Y recipe, `zenodo_leconte_chirp_segy_f32`, holds float32
amplitudes at a different width.
- `build.sh` (`scripts/segy_chirp.py build`) re-validates and writes
  `samples/<id>/sis1000_chirp_envelope_i16/<file>.i16le.bin`. It also writes
  `index/<id>/samples.jsonl` with the shape, the source SHA-256, min/max, the
  number of distinct values, and the zero and negative fractions, plus
  `filtered/<id>/build_stats.json`.
- `verify.sh` (`scripts/verify_segy_chirp.py`) re-decodes every trace on a
  separate code path (`struct` `>h` → `<h`). It compares the result byte for
  byte, re-checks every index field and statistic, applies the degeneracy
  thresholds (not constant, at least 256 distinct values, zero fraction below
  0.8, max at least 1,000), and checks the manifest sample count and byte
  total.
