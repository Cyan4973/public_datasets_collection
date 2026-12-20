# IXPE Level-1 GPD detector-unit-1 event live-time int32 development

## Outcome

Accepted `heasarc_ixpe_gpd_l1_event_livetime_pha_i32`. It is a single primary series, `ixpe_gpd_du1_l1_event_livetime_us_i32`: the native `EVENTS/LIVETIME` column of public IXPE Level-1 event files for detector unit 1. For every trigger of the Gas Pixel Detector, this column holds the live time accumulated on board since the previous trigger, in integer microseconds.

The candidate also proposed the `PHA` column. It was evaluated and dropped because the headers declare `TLMIN23 = 1` and `TLMAX23 = 60000`, which makes it a 16-bit-scale quantity that would be hollow at 32 bits. The dataset id keeps "pha" because the pipeline fixes the id; the README and manifest description explain this.

No IXPE material exists in `datasets/`, `attempts/dataset_status.tsv`, `pipeline/candidates.tsv` or the downstream corpus. Comparable families are absolute photon arrival-time lists (Fermi GBM TTE f64, HST COS f32), event-camera timestamps and 16-bit RR intervals. A non-monotonic, heavy-tailed, dead-time-corrected per-trigger interval series is a new quantity.

## Source and rights

- Source: HEASARC IXPE archive, `https://heasarc.gsfc.nasa.gov/FTP/ixpe/data/obs/<cycle>/<obsdir>/event_l1/ixpe<seg>_det1_evt1_vNN.fits.gz`
- Files: 52, one per observation directory and per target (name or 0.1° position match), cycles 01/02/03/04/05 = 12/11/12/10/7, DATE-OBS 2022-02-15 to 2026-09-12
- Pinned per file in `sources.tsv`: URL, full gzip size, ETag, Last-Modified, NAXIS1/NAXIS2, table offset, LIVETIME offset, EVENTS CHECKSUM/DATASUM keyword strings, and the SHA-256 of the decoded EVENTS table
- Full files total 9,138,342,555 bytes. Only gzip prefixes are fetched, 2,792,047,230 bytes in total.
- License: CC0 1.0 under the NASA SMD data license: "Unless the data file is marked with a restrictive notice or license, data that is provided from a NASA-led mission ... are licensed as Creative Commons Zero. There are no restrictions on the usage of these data." The HEASARC policy adds: "HEASARC materials are all available freely for your use."
  - IXPE is a NASA SMEX led by MSFC (`ORIGIN='MSFC'`), and the L1 headers carry no restrictive notice.
  - Encrypted proprietary `.gpg` files are skipped.

## Shape and conversion

Each `.fits.gz` file is a single gzip stream laid out as: primary HDU, EVENTS BINTABLE header, the fixed-width table (146 bytes per row), then the multi-GB `PIX_PHAS` heap.

`download.sh` fetches 16 MiB byte ranges from offset 0:
- each range must return HTTP 206 and the exact length;
- Content-Length and ETag are checked against the pins before any append;
- fetching continues until `zlib.decompressobj(31)` covers `header_end + NAXIS1*NAXIS2`;
- the decoded table is then validated semantically and its SHA-256 is checked against the pin.

The gzip CRC and the FITS DATASUM cover the whole file, so they cannot be checked on a prefix. That limit is documented, and the pinned table SHA-256 covers integrity instead.

`LIVETIME` sits at byte offset 24, computed from the TFORM list:
- the preceding columns are PAKTNUMB, TRG_ID, SEC and MICROSEC (all 1J), then TIME (1D);
- it is `1J` with `TUNIT='us'` and has no TZERO/TSCAL/TNULL.

Each sample is the whole column of one file, in table (trigger-time) order, byte-swapped to little-endian with no other change. Every row is kept: there is no STATUS, GTI or energy screening, so Level-1 background and particle triggers are present. Negative values, constant samples, fewer than 100 distinct values, a mode at or above 80%, and LIVETIME > ΔTIME + 2 µs for more than 1% of rows are all fatal in download, build and verify.

## Accepted output

- Primary series: `ixpe_gpd_du1_l1_event_livetime_us_i32` (int32, little-endian)
- Samples: 52
- Primary values: 28,665,528
- Primary bytes: 114,662,112
- Values per sample: minimum 88,862 (Ark 564), median 578,015, maximum 985,892 (4U 0614+091)
- Value range: 0 to 23,891,840 µs. Per-file maxima are 12.8M-23.9M.
- Per-file median: 15,679 µs (MCG-5-23-16) to 791,749 µs (Cen A)
- Share of values above 65535 per file: 12.5% (Cyg X-2) to 93.8% (Cen A)
- Distinct values per file: 79,218-496,503. Maximum mode share 0.154%; zeros 0.002-0.154%.
- Interval consistency (LIVETIME ≤ ΔTIME + 2 µs): at least 0.999987 in every file
- Sum of LIVETIME over ONTIME: 0.8028-1.0005
- Strict v2: OK. The nearest family is `sec_midas_stock_day_cancel_messages_u32`: fdist 0.1448, d_bf 6.42%, c_top3 6.43%, not a clone. gap_pct is -0.77%. No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate and verify:** `gate.py` passed with no warnings. I re-ran `verify.sh` myself: rc 0, 52 ok lines, totals identical to the manifest. A grep of `build.sh`, `build.py`, `ixpe_fits.py`, `selftest.py` and `download_check.py` found no network use, and there are no credentials anywhere in the recipe.
- **Header layout:** I decoded the EVENTS header of a pinned prefix myself. All 39 TTYPE/TFORM cards agree with LIVETIME at offset 24 and PHA at offset 66, and `TLMIN23/TLMAX23` is `1/60000`, which confirms that dropping PHA was correct.
- **Stored bytes (9 samples):**
  - residues mod 10 are uniform, so the lattice is 1 µs;
  - there is no sentinel value;
  - values use bytes 0-2 of the 32-bit word, so the width is honest;
  - no sample is a concatenation of files.
- **Raw table (MCG-5-23-16):**
  - ΔTIME − LIVETIME gives a dead time of 0.9-2.7 ms (median 1.19 ms);
  - sum(LIVETIME) equals the header `LIVETIME` keyword exactly (84,735.184 s).
- **Homogeneity:** I binned TIME into 16-s bins for six files. Some files contain short high-rate trigger episodes (lag-1 autocorrelation of log values about 0.7):
  - 0% of rows for Cen A, GX 9+1 and Cyg X-2;
  - 12.5% for Tycho and 36% for 4U 1916-053;
  - 67% for MCG-5-23-16, in 2.3% of its time.

  Quiet-period medians follow the source rate. I judge this one generation process: the same counter, unit, lattice and value support, with a non-stationary Poisson rate. It is not a mix of scales or tick sizes, and the README discloses that Level 1 is unscreened.
- **Rights:** I re-fetched both license pages. The quoted sentences are present, and IXPE qualifies as NASA-led.
- **Novelty:** `novelty.py --terms` finds only this candidate. `--type/--instrument/--archive` all return 0. `--url` crashes with an "Invalid IPv6 URL" tool bug, so I grepped the host and path instead: no matches outside staging.
- **Scope:** the cycle counts, DATE-OBS range, prefix total and every per-file statistic quoted in the README reproduce from `sources.tsv` and `file_stats.json`.
