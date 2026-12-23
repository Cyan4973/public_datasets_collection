# MAVEN LPW L0b HSBM-HF waveforms: native 14-bit E12 ADC codes (int16)

Raw high-frequency electric-field burst waveforms from the Langmuir Probe and
Waves (LPW) instrument on NASA's MAVEN orbiter at Mars, from the PDS PPI raw
bundle `urn:nasa:pds:maven.lpw.raw` v4.8, collection `data.hsbmhf`
(DOI 10.17189/808y-k296).

One primary series, `hsbm_hf_e12_adc_code_i16`: for each of 44 pinned UTC
days, all High Speed Burst Mode HF bursts of the day (4096 consecutive ADC
codes each, ~1 ms per burst) concatenated in native record order, written as
raw little-endian int16. One sample per day.

## Source and selection

- Day files `mvn_lpw_l0b_hsbmhf_YYYYMMDD_v02_rNN.cdf` under
  `https://pds-ppi.igpp.ucla.edu/data/maven-lpw-raw/data/hsbmhf/YYYY/MM/`,
  each with a PDS4 label (`.xml`) that declares the file size and MD5.
- `discover.sh` (authoring helper, not run by `download.sh`) reads the
  listings for 2015-01..2015-11, keeps v02 files dated 2015-01-15..2015-11-30
  with the highest rNN per day, and picks 4 evenly spaced listed days per
  calendar month (positions `floor((2i+1)n/8)` of the month's n days). It
  then fetches their labels and writes `sources.tsv` (day, revision, path,
  label size + MD5, burst count). `sources.tsv` is SHA-256-pinned in
  `download.sh`.
- Era: the LPW SIS (v32) says that before 2015-Jan-15 "the instrument
  was not set to optimal operational settings", so those days are excluded.
  From 2015-12 onward, daily HF bursts become sporadic. Within 2015 every
  month has 8-30 day files.
- Realized pin: 44 files, 996,591,628 bytes, 60,540 bursts
  (7 to 5,745 per day). If no day is dropped, that gives 247,971,840 int16
  values, i.e. 495,943,680 bytes.

## Record layout (why element 4097 is stripped)

The PDS4 label names the array `HSBM Packet Data (y)` (`local_identifier`
`data`, `IEEE754MSBSingle`, axes time x 4097). The LPW SIS
(`maven_sis_lpw_v32.pdf`, document collection of `urn:nasa:pds:maven.lpw`,
§5.2.1.9 and Tables 19/20) lists the record elements as
`1-4096 E12 DN, 4097 Orbit mode`. The CDF `LABELS` attribute of `data`
confirms this: 4096 x `E12 DN`, then `Orbit mode`.

Probes showed element 4097 to be a small integer (0, 1, 5, 11, 13) that is
constant over long runs of bursts (one probe day mixed 0 and 1). It is a mode word, not a waveform sample, so it is
dropped from every record, and its per-day histogram is kept in
`samples.jsonl` (`orbit_mode_counts`). Element 1 is an ordinary sample: it
continues the waveform. The "first point set to zero" note in the SIS applies
only to the LF product.

## Conversion

The pure-stdlib CDF v3 reader `scripts/cdf3.py` is copied from the accepted
`cdaweb_maven_static_d6_ion_event_epoch_tt2000_i64` recipe, with two changes:
UTF-8 attribute text, and tolerance of records allocated past MaxRec. It
walks CDR, GDR, the zVDR chain and the VXR tree (VXRnext chain, nested VXRs)
down to the VVR/CVVR leaves. Every probed and pinned file holds `data` as one
uncompressed VVR (checked on all 44 files by range-fetching header and
trailer). Multiple VVRs and GZIP CVVRs are still handled and self-tested.

For each record:

1. unpack 4097 `>f` values;
2. require each of the first 4096 to be finite, integral and in
   [-8192, 8191] (the native 14-bit signed lattice; CDF SCALEMIN/SCALEMAX and
   YRANGE are -8192..8191);
3. write them as `<h`.

Values are never rounded, clipped, detrended, de-interleaved or offset-removed.
The DC level, the even/odd-sample offset seen on some days, and rail clipping
all stay as recorded.

Realized build (2026-12-22, 44 days, 0 dropped): most days have a mean of
+720..+1030 codes and rail fractions (value -8192 or 8191) below 3%. Two
groups stand apart:

- 2015-04-17..2015-06-02 (6 of 44 days, plus 05-03 at 7.6%): rail fractions
  of 12-19% and day means of -590..-1430, a strong-signal / saturated
  regime;
- 2015-09-20: only 7 bursts, with 6.9% exact zeros.

The mean even-minus-odd offset per day ranges from -52 to +93 codes. 31 of
44 days use more than 10,000 distinct codes, and 11 days use all 16,384.

## Day policy (identical in build and verify)

A day produces no sample if any E12 value is non-finite, non-integral or out
of range (`non_integral_or_out_of_range`), if any orbit-mode word is not an
integer in [0, 255] (`bad_orbit_mode`), or if any `time_unix` falls outside
the UTC day ±300 s (`time_outside_utc_day`). Dropped days are listed in
`filtered/<id>/ingest_stats.json`.

The following are fatal rather than dropped:

- a change in layout: product name, variable types or dims, LABELS,
  `L0_DATAFILE` day, or record count versus the pinned label;
- a size or MD5 mismatch.

## Scripts

- `download.sh`: runs the self-test and checks the `sources.tsv` SHA-256.
  Fetches the NASA license page and the collection's DataCite record and
  checks both (CC0), plus a liveness range GET. Then, per day, it fetches the
  label and checks it against the pin, and fetches the CDF resumably
  (`curl -C - --speed-limit 1024 --speed-time 120`, no `--max-time`) into
  `.part`. The CDF must pass the size + MD5 check and the full structural
  decode before it is renamed into place.
- `build.sh`: decodes with `scripts/lpw_hsbm.py` and writes
  `samples/<id>/hsbm_hf_e12_adc_code_i16/<YYYYMMDD>.i16`,
  `index/<id>/samples.jsonl` and `filtered/<id>/ingest_stats.json`.
- `verify.sh`: `scripts/verify_samples.py` is a separate CDF walker that does
  not import the build code. It checks:
  - byte-exact re-derivation and matching drop reasons;
  - index fields, with min/max and rail counts computed from the stored int16;
  - per-sample non-degeneracy (>= 1,000 values, >= 64 distinct, not constant,
    not every burst constant);
  - that no two samples are byte-identical;
  - the floors and the manifest totals.
- `scripts/selftest.py`: synthetic network-encoded CDFs in 4 storage layouts
  (single VVR, nested VXR plus VXRnext, GZIP CVVR, records allocated past
  MaxRec). It checks byte-exact output on both paths and 10 rejection cases.

## License

NASA Science Data license: data from NASA-led missions "are licensed as
Creative Commons Zero" unless marked otherwise. The DataCite record of this
exact collection (10.17189/808y-k296) lists `cc0-1.0` and US Government work.
The in-file `Rules_of_use` is only a URL to the LASP MAVEN science page, not
a restrictive notice. `download.sh` re-checks both documents.

## Novelty and risks

- There is no LPW, HSBM or Langmuir-probe family locally or downstream
  (checked with `novelty.py` for the terms "maven lpw", langmuir, hsbm and
  lpw). The existing MAVEN recipes cover other instruments: STATIC (i64
  epochs), IUVS (i32), NGIMS (u32) and ROSE (f64). The only plasma-wave
  waveform families are 8-bit (Cassini RPWS WBR, Voyager 1 PWS).
- Strict v2 risk: raw int16 ADC waveforms may come close to other int16
  waveform families (seismic, acoustic or mains ADC). Its distinguishing
  structure is the 4096-sample burst discontinuities, the DC offset, the
  Nyquist-rate even/odd offset and the rail clipping. zlib 1.39 and xz 1.66
  on the 2015-11-17 day.
- Amplitude regimes vary across days with plasma conditions and orbit mode.
  Some days span about 1,500 codes. Others clip at both rails, with up to 19%
  of values on a rail in April-June 2015. All of it is the same instrument
  channel and ADC lattice, so the days were not split into separate series.
- Volume: about 496 MB of primary output, above the screener's 150-300 MB
  suggestion. The large Jan-Jun 2015 files (up to 94 MB) dominate even with 3
  days per month, so 4 per month was kept for sample count (44).
