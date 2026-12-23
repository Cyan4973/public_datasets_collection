# PANGAEA AWI Avaatech XRF core-scanner raw spectra, 10 kV / 1200 uA / 12 s / F1 run (uint16)

Raw energy-dispersive X-ray fluorescence spectra from the Avaatech XRF core
scanner at the Alfred Wegener Institute (AWI, Bremerhaven), published on
PANGAEA by Kuhn, G (2015) as 104 datasets titled *"X-ray fluorescence on
sediment core <core> (raw data from XRF-core scanner)"* (keyword
`awixrfraw2015`). Each dataset is a ZIP of ASCII `.spe` spectra (2048-channel
photon-count histograms, one per 10 mm down-core step), organised in run
folders by excitation setting (10, 30, 50 kV).

This recipe collects **one excitation regime only**: 10 kV tube voltage,
1.2 mA tube current, 12 s live time, filter F1 (Rh tube). This is the
light-element run (Al, Si, S, K, Ca, Ti, Mn, Fe K lines on a bremsstrahlung
continuum, Fe K-alpha near channel 320 at about 20 eV/channel, zero counts above about
10 keV, so about 49% zeros). 30 kV and 50 kV runs are never downloaded.

## Scope

| | |
|---|---|
| Cores pinned / downloaded | 49 (all qualifying of the 104 Kuhn 2015 datasets), 39,086 spectra |
| Cores (samples) built | 40 cores, 28,962 spectra, 118,628,352 bytes (59,314,176 uint16 values); 9 pinned cores dropped for counts > 65535 (see "uint16 overflow policy") |
| Download | 413,953,656 bytes (run byte spans 379.4 MB + ZIP central directories 34.5 MB); the full 49 ZIPs would be 2.04 GB |
| License | CC BY 3.0 (each JSON-LD record: `"license": "https://creativecommons.org/licenses/by/3.0/"`, `"conditionsOfAccess": "unrestricted"`) |

`cores.tsv` pins the 49 cores (DOI id, core, ZIP URL, ZIP size, Last-Modified,
central-directory offset/size/entry count/sha256, run folder, spectrum and
member counts, byte span). `excluded.tsv` lists the other 55 with the reason:

* 49 have no folder in this regime: 27 were scanned at 8 s / 1800 uA,
  4 at 10 s / 1000 uA (2010 runs, 50 kV first), 1 at 10 s / 1199 uA, 1 has
  no 10 kV run, and 17 use file names marked `No-Filter`, or with no settings
  in the name (different filter or naming scheme, so the regime cannot be confirmed).
* 4 have 2 to 4 folders in this regime, i.e. repeat scans (GeoB7196-1 first
  and second run, PS75/076-1 thawed and frozen, MD07-3082 and MD07-3100
  sections). They are excluded as ambiguous rather than picking one.
* 2 have regime spectra only in folders mixed with other settings.

Selection used only JSON-LD metadata and ZIP central-directory file names.
No spectrum values were looked at, so the set is not cherry-picked. The
selection rule is in `scripts/discover.py`; `discover.sh` documents and
re-runs the resolution.

## uint16 overflow policy

The `.spe` files store counts as unbounded ASCII integers. In carbonate-rich
cores the Ca K-alpha peak (channels ~180-187, ~3.7 keV) exceeds 65535 counts
in 12 s (first seen in PS69/246-1: 1347 of 1685 spectra above 65535, max
150,707). Such counts cannot be stored losslessly as uint16, and widening the
whole family to uint32 would leave the upper bytes almost always zero.
Policy: a pinned core with any channel count above 65535 is dropped whole
(never clipped, never partially kept). `download.sh` still fetches and
CRC-checks it, and logs the overflow. `build.sh` lists dropped cores in
`filtered/<id>/build_stats.json`, and `verify.sh` independently re-derives
which cores overflow and requires exactly those to be absent. It fails if
fewer than half the pinned cores remain. This is a value-based exclusion.
It biases the family towards siliciclastic / low-carbonate cores, and that is
part of the family's definition.

Realized: 9 of 49 cores dropped (PANGAEA ids 844233 PS69/246-1 with 1347/1685
spectra over, 844257 PS75/074-3 114/2147, 844259 PS75/076-2 1/100,
844311 PS1164-1 6/42, 844319 PS1772-8 18/1306, 844323 PS2082-1 85/1380,
844333 PS2608-1 18/1235, 844334 PS2610-3 5/1564, 844343 PS2820-1 1/665).
Kept cores have per-core maxima from about 30,000 to 62,561.

## Sample layout

One sample per core, `samples/<id>/xrf10kv_channel_counts_u16/<core>_PANGAEA.<id>.bin`:
all spectra of the selected run folder, spectrum-major (`[n_spectra, 2048]`),
little-endian uint16 photon counts exactly as written in the `.spe` `$DATA`
block. Spectra are ordered by (file-name core label, section label, depth in
mm parsed numerically, file name). That is down-core order inside each
section. Depths restart at each section, and section labels such as `0000`,
`0090`, `0488`, `00TC` (trigger core) or `0151W` are ordered by their leading
integer.

The natural record is one core's scan run: a single scanner session
producing a depth by energy matrix. It is published as one folder per core
and is the unit PANGAEA cites.
Individual spectra (2048 values, 4 KiB) would also clear the median floor, so
grouping by core is not used to pass a floor. Core is the natural boundary of
the measurement product.

Notes:
* PS69/291-1's run folder also contains 82 spectra of core PS69-292-2,
  scanned in the same run and filed under the same PANGAEA dataset. They are
  kept, and the core label in the sort key keeps them contiguous.
* Trigger-core (`TC`) sections scanned in the same run are kept.

## Pipeline

* `download.sh`: first sends one 1-byte range request per pinned ZIP, 2 s
  apart, so archived ZIPs are recalled from tape in parallel. Then, per core, it re-fetches the JSON-LD and checks the license,
  `conditionsOfAccess`, identifier and `contentUrl`. It then fetches the
  central directory and the run's single contiguous byte span with resumable
  range GETs. Each response must be a 206 whose `Content-Range` starts at the
  resume offset and totals the pinned ZIP size. 503 is retried with 60 s
  waits: hs.pangaea.de answers 503 "loading from tape" until archived ZIPs are
  staged. Validation:
  central directory sha256, local header and CRC32 of every member in the
  span, and every `.spe` parses as 2048 non-negative integer channels (counts
  above 65535 are logged, not fatal; the build drops such cores). Files are recorded in
  `downloads/<id>/sha256.tsv`.
* `build.sh` (`scripts/xrf_build.py`, `scripts/xrfzip.py`): locates
  members via central-directory offsets, inflates them, checks file-name
  regime and header regime (`$ACC_VOLT` 10.0, `$TUBE_CUR` 1.1985 to 1.2015 mA,
  `$MEAS_TIM` live 12 s), parses `$DATA: 0 2047` plus 2048 integers, sorts,
  and writes samples, `samples.jsonl` and `build_stats.json`.
* `verify.sh` (`scripts/xrf_verify.py`, does not import the build code):
  walks each span's local file headers sequentially, parses `.spe` with its
  own regexes, re-packs with `struct` and requires byte equality. It also
  rechecks index fields and manifest totals, and rejects degenerate samples
  (fewer than 256 distinct values, a mode share of 80% or more, max below
  1000, more than 5% all-zero spectra, duplicate samples, more than 1%
  identical neighbouring spectra).

## Attribution

CC BY 3.0: cite every dataset used, by DOI `10.1594/PANGAEA.<pangaea_id>`
(listed in `cores.tsv` and per sample in `samples.jsonl`). Example:
Kuhn, G (2015): X-ray fluorescence on sediment core PS2854-1 (raw data from
XRF-core scanner) [dataset]. Alfred Wegener Institute, Helmholtz Centre for
Polar and Marine Research, Bremerhaven, PANGAEA,
https://doi.org/10.1594/PANGAEA.844344. Instrument documentation:
hdl:10013/epic.45026.d004.

## Novelty

This is the first terrestrial lab XRF core-scanner line and the first
PANGAEA geochemistry instrument data in the corpus. The modality is the same
as `nasa_pds_m2020_pixl_xrf_histograms_u16` (stacked XRF photon-count
spectra), but the instrument, archive and count regime differ: about 1.8M
counts per spectrum here, a 49% zero tail at 10 kV, and strong down-core
similarity. An early Strict v2 gate on 3 cores (PS2854-1, PS81/264-1,
PS56/211-2) gave verdict **OK**. The nearest family was
`whole_body_pet_activity_u16` at fdist 0.34, there were no clones, and PIXL
was not among the nearest neighbours. On the full 40-core build (2026-12-22)
`zlsim.py gate` again gave **OK**: no redundant series, no sibling clones.
The nearest family is `whole_body_pet_activity_u16` at fdist 0.316 (threshold
0.15), with d_bf 0.19. The closest by compression is
`isis_emu_musr_positron_histogram_counts_u16` (d_bf 0.016, but fdist 0.65).
PIXL, Fermi GBM, MESSENGER GRS and SHERLOC are not in the top 10.
