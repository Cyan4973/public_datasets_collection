# USGS NAMSS B-87-84-TX CDP-stack reflection amplitudes (int16)

Post-stack marine reflection seismic: the 1984 WesternGeco 2D airgun survey
B-87-84-TX (W-BG / W-T lines, Galveston/Brazos area, offshore Texas). It was
acquired under a BOEM (then MMS) G&G permit and released after the 25-year
proprietary term through the USGS National Archive of Marine Seismic Surveys
(NAMSS). The traces are 120-fold CDP stacks, 1725 samples at 4 ms (6.9 s
two-way time). One sample is one complete seismic line, a 2D section
`[CDP trace, time sample]`, stored as little-endian int16.

- Source zip: <https://walrus.wr.usgs.gov/namss/data/1984/namss.B-87-84-TX.mcs.airgun.zip>
  (836,136,062 bytes, Last-Modified 2016-03-31)
- Survey page: <https://walrus.wr.usgs.gov/namss/survey/b-87-84-tx/>
- License: public domain. The NAMSS About page says: "Data downloaded from
  NAMSS are in the public domain and have no restrictions on usage or
  publication." (WebFetch gets 403 from Cloudflare, so the page is fetched
  with curl; download.sh fetches it again and checks the sentence.)

## Why int16 when the archive says IBM float

The SEG-Y files declare format code 1 (IBM float32), but every sample is an
integer inside the int16 range. A float32 attempt on 55 of these lines found
0 non-integral values among 198,426,750, with 366 values at -32768 and 359 at
+32767. That is the asymmetric two's-complement int16 clip. Every word had a
low byte of 0x00. The float container is a transcription artefact (the
EBCDIC header is a blank template), so this recipe emits the honest width.
The full 74-line build confirms it on all 260,763,075 values: 0 non-integral,
0 out of range, 436 at -32768 and 447 at +32767 against 0 at -32767 and
0 at +32766, 0 non-normalized IBM words, and 0 IBM words with a non-zero
low byte.
The build fails on any value that is non-integral or outside
[-32768, 32767]. verify re-encodes every stored value and compares it with
the source IBM word.

## Scope

The zip holds 96 SEG-Y members. Members are selected **by their binary
header**: (format, ns, dt, sorting, fold) = (1, 1725, 4000 us, 4, 120). That
keeps 74 lines; `members.tsv` pins them, and download.sh fails if the
header-selected set ever differs from it. The 22 excluded members are 7
fold-24 lines and 15 fold-120 lines with other trace lengths (ns 1723, 1700,
1697). They are a different processing product or record length, and are
logged in `downloads/<id>/excluded.tsv`.

| | |
|---|---|
| lines (samples) | 74 |
| traces per line | 449 - 4,626 (median 1,777); W-BG-059 is the longest |
| bytes per sample | 1,549,050 - 15,959,700 |
| total traces | 151,167 |
| total values | 260,763,075 |
| total bytes | 521,526,150 |

## Download

`download.sh` uses only HTTP range requests on the one zip, about 629.8 MB in
total:

1. HEAD Content-Length must equal 836,136,062, and a one-byte range GET must
   return 206.
2. About page: the public-domain sentence must be present.
3. Central directory + EOCD (7,047 bytes at offset 836,129,015), with a
   pinned sha256.
4. A 16 KiB head of each of the 96 SEG-Y members. The head is inflated and
   its binary header decides conformance.
5. The raw deflate stream of each conforming member (628,194,886 bytes in
   all). It is fetched resumably as 206 chunks appended to `.part`, with
   stall detection (`--speed-limit 1024 --speed-time 120`) and no
   `--max-time`. The stream is then inflated, CRC32-checked and walked trace
   by trace.

## Build / verify

- `build.sh` runs `scripts/namss_segy.py build`. It runs a self-test first
  (fixed IBM words, an int16 sweep, bad-word rejection, synthetic SEG-Y,
  deflate/CRC). For each line it inflates and checks the member, drops the
  3,600-byte file header and every 240-byte trace header, decodes each IBM
  word exactly, and writes
  `samples/<id>/cdp_stack_amplitude_i16/<line>.bin`. Outputs are the index
  `index/<id>/samples.jsonl` (shape, line, CRC, sha256, min/max, clip counts,
  zero fraction, distinct count) and `filtered/<id>/build_stats.json`.
- `verify.sh` runs `scripts/verify_namss.py` and does not import the build
  code. It does the following:
  - re-inflates and re-walks each member;
  - re-encodes each stored int16 to its normalized IBM word and compares it
    with the source word, using an `ldexp` decode for any non-normalized
    source word;
  - recomputes the statistics and applies the same degeneracy rules;
  - fails if a line repeats more than 1% of its traces verbatim from an
    earlier line;
  - checks the realized totals against the manifest.

## Notes

- Lines with segment suffixes (`055`, `055A`, `055_B`, `043A`, `043AA`,
  `043A_B`, ...) are separate members of the archive. verify reports exact
  trace repeats across all lines; the float32 attempt found none among its
  55 lines.
- Breadth keys: measurement_type `post_stack_reflection_seismic`,
  instrument_line `westerngeco_1984_marine_airgun_streamer_cdp_stack`,
  archive_collection `usgs_namss`. The nearest existing families are the
  chirp sub-bottom recipes (`usgs_cmgds_2000005fa_sis1000_chirp_envelope_i16`,
  `zenodo_leconte_chirp_segy_f32`).
