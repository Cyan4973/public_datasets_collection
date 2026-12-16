# HST COS FUV raw time-tag photon event clock TIME, segment A (float32)

One sample per Hubble Space Telescope Cosmic Origins Spectrograph (COS)
far-ultraviolet raw time-tag exposure on detector segment A: the full
`EVENTS.TIME` column of the MAST `<rootname>_rawtag_a.fits` file, in stored
(time-sorted) order, as little-endian IEEE float32. The values are copied
bit-exact from the native big-endian `1E` column.

## Material

- Quantity: per-event clock time in seconds since exposure start. The COS
  TIME-TAG clock ticks every 32 ms, so every value is a float32 near
  `k * 0.032`. The column never decreases and forms runs (many photons per
  tick when the target is bright). Run lengths follow the source count rate,
  plus dark counts, stim pulses and wavelength-lamp flashes. The raw file
  does not flag any of these, so all events are kept.
- Instrument: COS FUV cross-delay-line MCP detector, segment A (FUVA) only.
  Segment B, NUV MAMA rawtags, corrtag and calibrated products, and
  ACCUM-mode data are excluded. All three FUV gratings occur (G130M 70,
  G140L 47, G160M 27).
- Scope: 144 exposures from 144 distinct science proposals, 8 per year from
  2009 to 2026, 133 target names. Each file has 107,944 to 2,139,323 events
  (median 277,234) and an EXPTIME of 100 to 5,235 s. In total 72,644,946
  values (290,579,784 bytes) come from 661,063,680 downloaded bytes.
- Novelty: there is no COS family in the local corpus, the registry or the
  downstream registry (`novelty.py`). The only photon-arrival-time family is
  `fermi_gbm_tte_nai_photon_arrival_times_f64`, which is 64-bit
  trigger-relative MET with no tick lattice. `mast_fuse_fuv_ttag_raw_pha_u8`
  takes only the u8 pulse heights of a different mission's files.

## License

The MAST Data Use Policy (https://archive.stsci.edu/publishing/data-use)
says: "Most data hosted at MAST are in the public domain. Per NASA policy,
they are licensed under CC0". Its not-public-domain list names only DSS and
GSC. Every product used has CAOM `dataRights=PUBLIC`. `download.sh`
re-checks the policy page.

## Selection (`discover.py`, resolved 2026-12-15)

1. `Mast.Caom.Filtered`: HST, `COS/FUV`, `intentType=science`,
   `dataRights=PUBLIC`, spectrum. This gives 15,383 association records from
   956 proposals.
2. For each proposal, take the longest-exposure association and the middle
   one. List their products with `Mast.Caom.Products` and keep the PUBLIC
   `RAWTAG_A` files of 1-20 MB (at least about 105k events). That leaves 609
   proposals and 2,657 files.
3. For each year 2009-2026, visit the proposals in id order from 8 evenly
   spaced starting points and take one file per proposal (the median-size
   candidate first).
4. Probe each candidate's header and tail with range GETs. Required: COS,
   FUV, FUVA, TIME-TAG, SCI; TIME located by TTYPE with TFORM `1E` in
   seconds; `EXPFLAG=NORMAL`; NAXIS2 >= 100,000; a GTI HDU that ends at the
   file size; probed TIME values non-decreasing, on the lattice, and
   <= EXPTIME + 1 s.

`sources.tsv` pins each file's URL, size, NAXIS2, EVENTS data offset,
first/last TIME bit patterns, ETag and Last-Modified, plus metadata (year,
proposal, association, target, grating, cenwave, lifetime position).
COS raw files have no CHECKSUM/DATASUM keywords, and MAST regenerates them on
reprocessing, so no SHA-256 could be pinned before download. `download.sh`
records the SHA-256 of each file in `download_plan.tsv`, and `build.sh` and
`verify.sh` enforce it.

## Scripts

- `download.sh`: fetches the policy page and the 144 files with
  `curl -L -C -` and a stall-based speed limit. It checks each file's size,
  walks its full HDU chain, checks the pins, checks the TIME lattice, and
  records the SHA-256.
- `build.sh` (`scripts/build.py`, `scripts/cos_rawtag.py`): decodes TIME by
  byte-lane slicing of the row table and writes
  `samples/<id>/cos_fuva_rawtag_event_time_f32/<rootname>_rawtag_a.f32le.bin`
  and `index/<id>/samples.jsonl`. Index min/max come from the stored float32
  values.
- `verify.sh` (`scripts/verify.py`): uses an independent FITS card reader and
  decodes with `struct.iter_unpack` over whole rows. It byte-compares every
  sample and checks: values non-decreasing; lattice deviation <= 2 ulp;
  0 <= TIME <= EXPTIME + 1 s; >= 500 distinct ticks and mode share <= 0.5
  per sample; no duplicate streams; one exposure per proposal; >= 15 years;
  manifest totals.

## Caveats

- The event clock runs a few ticks past the nominal EXPTIME (0.15-0.23 s
  observed), so the end bound is EXPTIME + 1 s, not the single tick the
  candidate card suggested. In some exposures the events stop well before
  EXPTIME (up to 726 s early).
- Count rates differ by more than two orders of magnitude, from dark-like
  (~1 event per tick) to bright (hundreds per tick). All exposures share one
  clock, one unit and one generation process.
- If MAST reprocesses a file again, its size or pins may change, and
  `download.sh` will fail instead of silently accepting different bytes.
  Re-run `discover.py` to re-pin.
