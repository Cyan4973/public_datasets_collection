# Jason-3 S-GDR Ku-band 20 Hz power waveforms (int32)

Native int32 Ku-band radar-altimeter echo waveforms from the Jason-3
Poseidon-3B altimeter. Each 20 Hz echo has 104 range gates, stored in counts
x 1000. The source is the GDR-G S-GDR ("GDR - Expertise dataset") pass files
archived by NOAA NCEI. One sample is one complete half-orbit pass: the whole
`/data_20/ku/power_waveform` matrix (n_20hz x 104, 57,026-67,035 echoes in the realized passes),
written unchanged in source row-major order.

## Source and selection

- Archive: <https://www.ncei.noaa.gov/data/oceans/jason3/gdr_g/s_gdr/>,
  one directory per cycle, one file per pass
  (`JA3_GPS_2PgP<cycle>_<pass>_<start>_<end>.nc`, about 31 MB each).
- Product baseline: the archive holds cycles 500-513 (Processing Baseline G
  v1.00, L2 library V7.3p1, Pilot 7.1.0), 600-637 and 700-710 (Baseline G
  v1.01, L2 V7.3p2). The Processing Pilot changes from 7.1.0 to 7.2.0 between
  cycles 610 and 614 (probed). The recipe pins exactly `source = "Processing
  Baseline G v1.01"` and `references = "L1 library=V6.2, L2 library=V7.3p2,
  Processing Pilot=7.2.0"`, and only considers cycles >= 614.
- Selection (`discover.sh`, recorded in `sources.tsv`): 28 complete cycles
  (254 passes each) from 614 on. Take 24 at evenly spaced indices, and in the
  k-th chosen cycle take pass `1 + (53 k mod 254)`. Ascending and descending
  passes alternate, and the ground tracks spread over the globe (ocean, ice
  and land). Realized cycles: 614-617, 619-625, 627, 629, 630, 634, 636,
  700-703, 705, 708-710 (2025-11-01 .. 2026-10-10).
- Pinned per file: size, ETag, Last-Modified and row count. NCEI publishes no
  checksums. The SHA-256 column of `sources.tsv` was filled in during the
  build phase from the digests `download.sh` observed on the first download
  (2026-11-30, `downloads/<id>/sha256.observed.tsv`). `download.sh`, `build.sh`
  and `verify.sh` all enforce these pins.

## Decode

The files are NetCDF4/HDF5 (superblock v0, version-2 object headers, dense
attribute storage). The recipe imports the repository's pure-stdlib reader
`datasets/cloudnet_lindenberg_chm15k_beta_raw_f32/scripts/h5lite.py` without
forking it. The variable is int32 LE, deflate (level 6) only, with chunks
(R, 35), where R = ceil(n/3). That gives 3 x 3 chunks with gate tiles of
35/35/34. The last gate tile and the last row tile are padded with
`_FillValue`. The build crops them to (n, 104) and checks that the padding
is all fill. `scripts/jason3_wf.py selftest` checks the tiling, cropping, B-tree
walk and fill policy on synthetic data before every download, build and
verify run.

## Values and missing data

- The stored int32 is emitted as is. `scale_factor` 0.001 is documented, not
  applied.
- Zeros are real: the thermal-noise gates before the leading edge.
- `_FillValue` 2147483647 is allowed inside the shape only as whole fill
  echoes. Such echoes are counted per sample and kept in place. A row that
  mixes fill and data is fatal, and so is more than 2% fill echoes in a
  pass. Range-request probes of three selected passes (627/076, 615/054,
  703/246) and of 708/001 found no fill.
- Realized over the 24 passes: no fill echoes at all, values 0 .. 1,308,617,
  44-66% of values above 65535, 18,685-24,571 distinct values per pass
  (minimum c620_p012, maximum c630_p182), 2.0-7.1% zeros.
- Value structure (measured on all 24 passes). The values are not a dense
  21-bit range:
  - Within each range gate, a pass holds at most 256 distinct stored values.
    Per-gate distinct counts are 116-256.
  - Stored values are, to within about +-10, `k x c_g`. `c_g` is about
    1000-1046, which is 1000 x the per-gate low-pass-filter correction. The
    smallest positive value is about 1040-1042 at gate 0, 1001-1002 at gate
    50 and 1006-1008 at gate 80, and it is stable from cycle 614 to 710. `k`
    is the onboard compressed waveform count: consecutive up to about 170,
    then increasingly sparse up to about 1250.
  - The per-pass distinct values come from combining these 104 per-gate
    lattices.
  - All values are below 2^21, so the most significant byte is always zero.
  - The int32 is the S-GDR's native stored variable, not a local widening.
    The onboard codes themselves are not available in this product.

## Output

- `samples/<id>/jason3_sgdr_ku_power_waveform_i32/c<cycle>_p<pass>.i32`:
  raw little-endian int32 files.
- `index/<id>/samples.jsonl`: one row per sample, with shape, cycle, pass,
  source file, sha256, and fill/zero/distinct/min/max statistics.
- Planned: 24 samples, 161,837,624 values, 647,350,496 bytes, from a
  768,157,169-byte download.

## License

The files are produced by CNES, not by the U.S. Government, so no U.S.
public-domain claim is made. The Jason-3 Products Handbook
(SALP-MU-M-OP-16118-CN, issue 2.1, 21 June 2021, section 2.5.2 "Access to
off-line data") says: "The IGDR and GDR families of files are produced solely
by CNES, and are available to users from National Centers for Environmental
Information (NCEI ...), and from the French ... AVISO ... ftp server." The
files' `institution` attribute is CNES (SALP).

NOAA NCEI distributes them with public access. The NCEI ISO record
`gov.noaa.nodc:Jason3-xGDR` says `accessLevel: public`. Its only use
constraint is a citation request ("Cite as: NOAA/NESDIS OSPO; NOAA/NESDIS
OSDPD (2020). Jason-3 Level-2 ... (X-GDR) ..."), and it adds "Distribution
liability" and "Use liability" disclaimers. It states no use or
redistribution restriction. Rights rest on this public-access agency archive
distribution. That is the same basis as the accepted NASA PDS recipes for
CNES-built instruments, e.g. `nasa_pds_msl_chemcam_libs_edr_spectra_u16`.
Keep the NCEI citation and the CNES attribution.

## Scripts

- `discover.sh`: regenerates `sources.tsv` with metadata requests only.
- `download.sh`: resumable curl fetch, then size, attribute and decode
  validation.
- `build.sh`: decodes the local files and writes the samples and the index.
- `verify.sh`: re-derives every sample independently, compares bytes, and
  re-checks statistics, the index and the manifest totals.
