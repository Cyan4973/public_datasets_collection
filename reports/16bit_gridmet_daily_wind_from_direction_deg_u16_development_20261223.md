# gridMET daily 10 m wind-from direction UInt16: development report

## Outcome

Accepted `gridmet_daily_wind_from_direction_deg_u16`. The recipe produces one primary UInt16 series: the gridMET (METDATA, Abatzoglou 2013) daily mean 10 m wind direction, which is the direction the wind blows from, in integer degrees clockwise from north. Each sample is one complete daily CONUS field at 1/24 degree.

This is the corpus's first gridded wind-direction field at any width. Wind direction exists elsewhere only as station series: the local `noaa_isd_lite` and the downstream le-u16 `isd_wdir`. `noaa_ndbc_swdir_wave_direction_alpha1_u16` is a spectral wave quantity. Novelty kind: `new_source`.

## Source and rights

- Source: Northwest Knowledge Network (University of Idaho) METDATA directory, `https://www.northwestknowledge.net/metdata/data/th_{YYYY}.nc`.
- Pinned files: 1980, 1990, 2000, 2010 (rewritten 2019-08-01), 2021 (2022-03-03) and 2024 (2025-03-03). Each is pinned by Content-Length, ETag, Last-Modified and sha256, and they total 168,176,625 bytes.
- 2020 is excluded because `th_2020.nc` still carries `last_permanent_slice=306`.
- License: CC0 1.0. The COPYRIGHTS block of https://www.climatologylab.org/gridmet.html has a `rel="license"` CC0 badge and says "To the extent possible under law, John Abatzoglou has waived all copyright and related or neighboring rights to gridMET".
- The same page also states that METDATA "is free of known copyright restrictions" and links the NKN directory as the direct NetCDF download.
- `download.sh` re-fetches the page and checks both strings on every run.
- Access is anonymous; there are no credentials and no personal data.

## Shape and conversion

- Variable `wind_from_direction` in each file is HDF5 uint16 LE with dataspace (365|366, 585, 1386). It is chunked (61, 98, 231), compressed with deflate level 9, and indexed by a version-1 B-tree. Attributes: `_Unsigned='true'`, `scale_factor 1.0`, `add_offset 0.0`, `_FillValue = missing_value = 32767`.
- The decoder is a pure-stdlib reader: `scripts/h5lite.py`, byte-identical to the copy in the accepted GOES GLM recipe.
- Edge chunks are cropped, and the output is written in stored C order: lat descending from 49.4 N, lon ascending from -124.7667. Values are unchanged.
- Days: the 1st and 15th of every month, with the slice index `(date - Jan 1).days`, so leap years are handled.
- The fill 32767 is kept. It is one static non-CONUS mask covering 326,931 of 810,810 cells (40.32%) in every sample.
- 360 is kept as stored. It occurs only in the 2021/2024 operational rewrites (47 samples, 28,871 cells); the 2019-reprocessed 1980–2010 files encode north only as 0.
- Each field is an exact 3x3 nearest-neighbour replication of the 1/8-degree NLDAS-2 wind lattice. Neighbours inside a block are always equal, and about 12–23% are equal across block edges. That is the published gridMET representation, not a local transform.

## Accepted output

- Primary samples: 144, each 585 x 1386 = 810,810 UInt16 values (1,621,620 bytes)
- Primary values: 116,756,640
- Primary bytes: 233,513,280
- Date span: 1980-01-01 to 2024-12-15, 24 days per year
- Non-fill range: 0..360, with 332–361 distinct values per sample; 30.52% of non-fill values are above 255
- Distinct fill masks: 1
- Aggregate SHA-256 of all samples, concatenated in index order: `91dd6ff0bbd5d9c1fea59d19a2c147905fe7e81d6dde331690e28675f32d3b8d`
- Strict v2: STRONG. The nearest family is `umich_nclt_hokuyo_utm30lx_range_scans_u16` (fdist 0.50, d_bf 1.75). The best brute-force ratio is 34.4 against a production gap of -10.15%. There are no redundant series, sibling clones, fill warnings or interleave warnings.

## Judge checks

- `gate.py` passes with no warnings.
- I ran `verify.sh` myself: exit 0. The selftest passed, all 144 samples are byte-identical to the independent creation-order / typed-gather decode, and every index row matches the histogram recompute.
- `build.sh` and `verify.sh` use local files only.
- `h5lite.py` has the same sha256 as the accepted copy.
- The six local downloads match the pinned sha256 values.
- I read the licence HTML myself; the CC0 waiver names gridMET, and the same page links the exact NKN directory.
- Stdlib byte inspection of samples spanning all six years:
  - fill count is constant, and an ASCII mask map shows the CONUS outline correctly;
  - seasonal modes are physically right (about 295 deg in January, about 205 deg in July);
  - value-mod-10 shares are flat, and wrap seams are present;
  - at most 0.8% of non-fill cells are equal between any two days;
  - 3x3 block replication is confirmed on both axes and identical across all years;
  - spatial-equality and zlib statistics show no regime shift between the 2019-reprocessed and the operational files.
- `novelty.py --terms` and `--type/--instrument/--archive` find no prior use. The `--url` mode crashed on an unrelated corpus URL with a ValueError, so I grepped the manifests, registry and ledger for the host by hand: 0 matches.
- Notes for downstream: two north encodings (0 and 360) coexist in the newer years, and 8/9 of the cells are deterministic block copies of the 1/8-degree driver field. Both are native to the source.
