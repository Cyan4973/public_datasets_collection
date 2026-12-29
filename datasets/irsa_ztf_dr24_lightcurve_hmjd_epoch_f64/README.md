# ZTF DR24 lightcurve epochs (hmjd), native Parquet float64

Per-detection Heliocentric Modified Julian Dates (`hmjd`, days) of every epoch
of every lightcurve in 50 whole files of the Zwicky Transient Facility (ZTF)
Data Release 24 lightcurve release, as served by the NASA/IPAC Infrared Science
Archive (IRSA). Each release file holds all lightcurves of one ZTF
**field / CCD / quadrant / filter** (`ztf_<field>_<zg|zr|zi>_c<ccd>_q<q>_dr24.parquet`).
One sample is the file's `hmjd` list column, flattened in stored order
(lightcurve after lightcurve, epochs as published), written as little-endian
IEEE-754 float64, bit-exact.

## Material

- Quantity: HMJD = HJD - 2400000.5 at mid-exposure, for the approximate
  position of the object, "double precision truncated to 5 decimal places in
  order to resolve high-cadence observations" (IRSA schema). Values are on an
  exact 1e-5-day (0.864 s) lattice between about MJD 58195 and 60970
  (March 2018 to late 2025).
- Structure: a sawtooth. Each lightcurve is an ascending list of epochs, and all
  lightcurves of a file are drawn from the same exposure sequence of that
  quadrant and filter (probes: 500-4,000 distinct epochs among 0.1-5M values per
  file). The stream therefore has strong long-range repetition, which is real
  publisher content and not a local artefact.
- Homogeneity: one quantity, unit and lattice; one publisher pipeline and file
  writer (pandas / parquet-cpp-arrow 11.0.0); one generation process (ZTF
  exposure epochs plus a per-position heliocentric correction). The g, r and i
  files are included together because the column is the time axis, not the
  photometry. Files differ only in cadence density (epochs per lightcurve,
  number of lightcurves), which is natural variation of one process.
- Not emitted: `mag`, `magerr`, `clrcoeff` (float32), `catflags` (int32),
  `objectid`, `nepochs`, `objra`/`objdec`, and the pandas index.

## Source and selection

- Release: https://irsa.ipac.caltech.edu/data/ZTF/lc/lc_dr24/ (README.txt:
  187,936 Parquet files, one per field / chip / quadrant / filter; checksum.md5
  lists all of them, sorted, with MD5s).
- `scripts/discover.py` (run once on 2026-12-29, metadata only) takes 50
  start positions evenly spaced through the sorted checksum.md5 list,
  `floor((2k+1)·M/(2·50))`. From each it walks forward in list order to the
  first file whose footer reports at most 2^23 (8,388,608) hmjd epochs
  (64 MiB as float64). The cap keeps the recipe under 1 GB without cutting any
  file. Files above it are skipped whole and never truncated.
- **Known bias:** the cap skips the densest high-cadence quadrants. In a
  60-file probe about 15% of files exceeded 2^23 epochs (up to 77M). The final
  walk skipped 487 over-cap files, almost all in contiguous dense
  Galactic-plane field blocks (fields 639, 827, 828, 659, 638, 640, 384, 806,
  ...), so the recipe under-represents the high-cadence plane survey.
- Realized scope: 50 files from 50 distinct fields (26 zg, 19 zr, 5 zi),
  1,364,676 lightcurves, 119,730,828 epochs = 957,846,624 bytes. Per file:
  39,963 to 8,115,610 epochs (median 1,254,851). The download is
  173,053,550 bytes of ranges plus about 15.8 MB of checksum list and pages.
  The total sits close to the 1 GB cap: with each file capped at 64 MiB it
  cannot exceed it, but it is not small.
- Each pinned file's path, size, ETag, MD5 (from checksum.md5), footer length
  and SHA-256, row count, hmjd chunk layout, level count and footer min/max
  are listed in `resources.tsv`.
- IRSA also publishes the same lightcurves as a HATS collection on AWS
  (`s3://ipac-irsa-ztf/ztf/enhanced/dr24/lc/hats/`). It was probed and not
  used: its partition files mix fields, so the only bounded unit is a Parquet
  row group, which holds 4-38M hmjd values (30-300 MB) each. That would allow
  only about 7 samples under 1 GB, and a row group is a writer batch rather
  than a natural record.

## Pipeline

- `download.sh`: runs the parser self-test. It fetches and content-validates the
  IRSA terms page, the AWS registry entry `ztf.yaml` and the IRSA ZTF mission
  page, then the release README.txt and checksum.md5. Every pinned file must
  still be listed with its pinned MD5. Per file it then makes two HTTP range
  GETs: the footer (pinned SHA-256) and the hmjd column chunk only. Both must
  carry the pinned ETag and object size. The file is then decoded and
  validated (`scripts/ztf.py check`) before it is marked complete. Re-runs skip
  completed files.
- `build.sh`: self-test, then decode each chunk (`scripts/ztfpq.py`: Snappy,
  Thrift compact, RLE/bit-packed repetition levels of width 1 and definition
  levels of width 2, PLAIN dictionary + RLE_DICTIONARY pages, PLAIN fallback)
  and keep the present elements (definition level 3). It writes
  `samples/<id>/hmjd/<ztf_FFFFFF_zX_cCC_qQ>.bin`, `index/<id>/samples.jsonl`
  and `filtered/<id>/ingest_stats.json`. The stats hold, per file, the
  lightcurve count, dropped null/empty lists and null items, the distinct
  epochs, any within-lightcurve decreases, and page/encoding counts.
- `verify.sh`: independently re-assembles the lightcurves from their
  repetition/definition levels (Dremel assembly), flattens the present epochs
  and compares the result byte for byte. It re-checks the lightcurve count
  against the footer row count, plus finiteness, the 58000-61500 range, the
  exact 1e-5 lattice (`float('%.5f' % v) == v`) and the footer min/max
  statistics. It also checks the index fields (stored-float64 min/max, SHA-256),
  rejects duplicate and degenerate samples, and checks the manifest totals,
  the 1 GB cap and the acceptance floors.

Pure standard-library Python. Parser self-test: `scripts/selftest_ztfpq.py`
(synthetic nested chunks with null/empty lists and null items, dictionary,
PLAIN fallback, v1/v2 pages, two nesting depths, and negative cases).

## License

CC0-1.0 under IRSA's public-data terms
(https://irsa.ipac.caltech.edu/data_use_terms.html, section 1.1): "Most data
served by IRSA are public, with no usage restrictions, and fall under a CC0
license as per NASA policy ... This license is conveyed with the data when it
is shared with a third party." The only copyrighted exceptions IRSA lists are
Euclid and DSS. ZTF is NSF/partnership-funded rather than NASA-led, so the
basis is IRSA's own terms for the public data it serves. The AWS Open Data
registry entry for ZTF, managed by IRSA, points its `License` field at the
same page for the DR24 lightcurves.

Please cite DOI 10.26131/IRSA598 and follow the ZTF acknowledgement ("Supported
by the National Science Foundation and a collaboration including current
partners Caltech, IPAC, ...; Operations are conducted by COO, IPAC, and UW")
and the IRSA acknowledgement guidelines (https://irsa.ipac.caltech.edu/ack.html).
