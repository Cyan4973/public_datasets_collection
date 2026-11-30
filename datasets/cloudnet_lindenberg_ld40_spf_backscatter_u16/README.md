# cloudnet_lindenberg_ld40_spf_backscatter_u16

The recipe collects native integer backscatter profiles from the DWD Vaisala (Impulsphysik) LD40 lidar ceilometer
**'SPF'** at the Lindenberg Meteorological Observatory (MOL-RAO, 52.208 N, 14.118 E). The
values come from the instrument's raw ASCII `.BSC` files, which ACTRIS Cloudnet archives
(`https://cloudnet.fmi.fi/api/raw-files`, instrument uuid
`a0dac4c9-69e7-4e3e-8387-2f4bc55330d2`, PID
`https://hdl.handle.net/21.12132/3.a0dac4c969e74e3e`).

## Material

- Natural record: one raw six-hour `.BSC` file holds 360 one-minute profiles x 1301 columns
  (0, 10, ..., 13,000 m). The recipe emits the contiguous backscatter range gates 0-762
  (0-7,620 m) of every profile as one little-endian `uint16` time x range matrix of 360 x 763
  = 274,680 values (549,360 bytes). Columns 763-1300 are parsed and validated but not emitted
  (see "Excluded columns").
- Values: non-negative zero-padded 5-digit integers, as the instrument writes them (native
  LD40 backscatter codes). The file does not state the physical scaling, and none is applied.
  Realized in the emitted window: per-file maximum 138-20,641 (median 2,372); no value above
  32,767; 154 of 184 files exceed 255 (30 clear-sky files peak at 255 or less). Signal lies
  mostly below about 4 km. The noise floor is at most 219 above 4 km and at most 30 from
  7,000 m up. Zero is the modal value in 180 files (1 in the other 4). Noise floors in 2013
  are more often exactly 0: the median zero fraction is 0.339 in 2013 and 0.227-0.264 in
  2006-2012. Any value above 65535 is fatal.
- Scope: one 12:00-17:59 UTC file per half-month for 2006-2013, giving **184 samples**,
  50,541,120 values and 101,082,240 bytes. The eight half-months of the Mar-Jul 2010 outage
  (2010-03-01, 03-15, 04-01, 05-15, 06-01, 06-15, 07-01, 07-15) have no eligible file and are
  absent. In 45 slots the nominal day (1st / 15th) has no complete file, so the slot uses the
  first later day of the same half-month that has one.
- Homogeneity: one unit (SPF), one gate lattice (the header line is byte-identical in all
  files and checked), one cadence (exactly 360 one-minute profiles stamped 12:00..17:59; stamps may jitter by one minute, i.e. a skipped stamp next to a repeated one, counted per sample as `timestamp_repeats`; realized in 2 files: SPF_20080102 with 25 and SPF_20100104 with 29, all others 0) and one time-of-day window.
  Only complete 2,824,103-byte files are used. Excluded: the second Lindenberg LD40 unit
  'MIR', the 2,816,280-byte files (359 profiles) and the other short or long variants.

## File format (checked strictly)

The file has 361 lines, each 7,821 bytes + CRLF (every line, header included, ends with a
space before the CRLF; that trailing space is omitted below):

```
DATE     TIME  00000 00010 ... 13000
22.02.13 12:00 00092 00200 00197 ... 00001
```

Each data row has 1301 value columns. Columns 0-762 (0-7,620 m) are backscatter and are
emitted. Columns 763-835 are the status block and columns 836-1300 are noise floor; both are
validated and dropped. The header line must be byte-identical to the 0-13,000 m, 10 m lattice.
Data stamps must start at 12:00, end at 17:59 and advance by 0-2 minutes per row.

## Excluded columns

- Gates 763-835 (7,630-8,350 m) are not backscatter. They hold a fixed-position block of
  instrument status words that the source does not document. The block appears in every row
  of every file: 53-56 always-zero columns plus about 20 slots with values of 6,000-51,579.
  Every raw value above 21,951 comes from this block. The recipe does not emit it, but both
  decoders require gates 763-766, 769-778, 780, 781, 793, 794 and 802-835 to be exactly 0 in
  every row (true in all 66,240 rows), so a shifted column layout fails loudly.
- Gates 836-1300 (8,360-13,000 m) never exceed 36 in any row of any file, so they hold only
  the noise floor. Keeping them would mean either a gapped range axis (0-762 + 836-1300) or
  emitting the status block. Cutting at 762 keeps a contiguous 10 m lattice and loses no
  atmospheric signal.

## Scripts

- `discover.sh` (authoring only) turns the 18.9 MB raw-files listing into `sources.tsv`
  (slot, date, uuid, filename, size, md5). `scripts/ld40.py` pins `sources.tsv` by SHA-256.
- `download.sh` checks each per-file API record (`/api/raw-files/<uuid>`) against the pin.
  It then fetches each file whole: the server ignores Range, so it uses curl with retries and
  a speed-limit stall guard, without `-C -` or `--max-time`. Each file must pass size + MD5 +
  a full structural decode. Expected download: 519,634,952 bytes of `.BSC` plus about 0.4 MB
  of JSON.
- `build.sh` decodes by fixed-width byte slicing. It writes the samples,
  `index/<id>/samples.jsonl` (per-sample zero fraction, modal value and share, min/max,
  distinct count, source uuid/md5) and `filtered/<id>/ingest_stats.json`.
- `verify.sh` runs an independent decoder (text lines + whitespace tokens + regex), compares
  bytes, recomputes the statistics and checks the index rows and manifest totals.
- `scripts/ld40.py selftest` runs a synthetic file plus negative cases before every stage. The
  synthetic file carries zeros at the asserted status-block gates and status-like values at
  782-792 and 798-801. Among the negative cases, a non-zero value at status gate 763, 770 or
  835 must fail in both decoders.

## Degeneracy policy

There are no missing-value codes. Zero is a genuine measured value. Each sample must be
non-constant, have at least 50 distinct values, have a modal-value share below 0.90 (the
breadth gate's fill flag is 0.80) and have differing first and last profiles. Duplicate samples
are fatal.

Realized in the emitted window:
- distinct values per file: 85-5,317 (median 811). 38 genuine clear-sky files have fewer
  than 200, for example SPF_20061215 with 85 (max 138), SPF_20061116 with 91 and SPF_20070916
  with 93. They are kept and not swapped.
- zero fraction: 0.120-0.529 (median 0.261).
- modal share: at most 0.529 (SPF_20131204). No file reaches 0.8.

## License

docs.cloudnet.fmi.fi, section "License": "Cloudnet data is licensed under a Creative Commons
Attribution 4.0 international licence." The statement covers the whole portal. The raw-files
API publishes no separate terms, and its files are served anonymously alongside the products.
The accepted `cloudnet_lindenberg_chm15k_beta_raw_f32` recipe is the precedent for this
licence text. Attribution: ACTRIS Cloudnet / DWD Lindenberg, instrument PID above.

## Novelty

The only recipe from the same host is `cloudnet_lindenberg_chm15k_beta_raw_f32`. It uses a
different instrument (Lufft CHM15k, 2024), a different file family (CloudnetPy NetCDF4
product) and stores float32 calibrated beta. This recipe uses the heritage 2004-2014 LD40 ASCII
format at its native integer resolution. No lidar or ceilometer backscatter family exists at
16 bits locally or downstream (per the scout's novelty check).
