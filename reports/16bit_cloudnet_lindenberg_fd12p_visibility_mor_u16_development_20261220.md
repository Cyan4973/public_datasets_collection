# Cloudnet Lindenberg FD12P 1-minute visibility (MOR) uint16 development

## Outcome

Accepted `cloudnet_lindenberg_fd12p_visibility_mor_u16`. It holds the 1-minute meteorological optical range (MOR, forward-scatter horizontal visibility) of the single DWD Vaisala FD12P present-weather sensor at the Lindenberg Meteorological Observatory (MOL-RAO). The values are taken from the raw daily logger files archived by ACTRIS Cloudnet and stored unchanged as little-endian uint16 integer metres.

The family is distinct from the accepted Cloudnet Lindenberg recipes, which are ceilometer backscatter from the LD40 (u16) and CHM15k (f32): those are different instruments, quantities and files. It is also distinct from `knmi_uurgeg_hourly_visibility_vv_code_u8`, which holds hourly categorical SYNOP visibility codes rather than continuous 1-minute MOR in metres. Downstream, the only 16-bit visibility family is `appl_visibility`, a single 39 KB column of interpolated hourly airport visibility. The novelty is therefore new content in a known modality, at 1 m and 1-minute resolution, from a new instrument line. Strict v2 measured it STRONG: the nearest family is `nasa_pds_msl_sam_tls_laser_scans_i16` at fdist 0.411.

## Source and rights

- Listing: `https://cloudnet.fmi.fi/api/raw-files?instrument=fd12`. On 2026-12-20 it held 3,926 records from one instrument: 'DWD FD12P', uuid `fcb1c89a-b443-4692-a1c9-7e17c168629d`, PID `https://hdl.handle.net/21.12132/3.fcb1c89ab4434692`, owner German Meteorological Service (DWD), site lindenberg, dates 2004-01-01..2014-11-17.
- Files: `https://cloudnet.fmi.fi/api/download/raw/<uuid>/PWyymmdd.DAT`. The endpoint ignores HTTP Range, so each file is fetched whole.
- Pinned: 3,904 files of at least 60,000 B (470,184,750 B on disk), each by uuid, size and md5, in `sources.tsv`. The SHA-256 of `sources.tsv` is pinned in `scripts/fd12.py`. The 22 smaller files are partial days plus one corrupted file, PW060819.DAT.
- License: CC BY 4.0. docs.cloudnet.fmi.fi states: "Cloudnet data is licensed under a Creative Commons Attribution 4.0 international licence." This portal-wide statement is the same basis as the accepted `cloudnet_lindenberg_ld40_spf_backscatter_u16`, which uses raw files from the same raw-files API, site and owner.

## Shape and conversion

- **Natural record:** one UTC day. Each sample holds that day's valid 1-minute MOR values from `PWyymmdd.DAT`, in time order.
- **Field:** the second token after the `FD` tag, in the FD12P message-2 order status, 1-minute MOR, 10-minute MOR. It is an ASCII integer in metres, stored unchanged as uint16.
- **Not emitted:** the 10-minute running mean, the status token, the present-weather codes and the precipitation fields.
- **Line rules:**
  - printable ASCII;
  - the date equals the file date;
  - a valid `HH:MM[:SS]` time (2004-2006 lines carry seconds);
  - status `100` or `102`;
  - MOR of 1-5 digits in 0..50,000;
  - a structural check on the 10-minute token.
- **Dropped, never clipped:** `/////` values (status 101, 17,730 lines), corrupted lines and duplicate or backwards minute stamps (2,183 duplicates, keeping the first). A missing minute shortens the day; no sentinel is inserted.
- **Day rules:** at least 1,000 values, modal share below 0.80 and at least 50 distinct values.
- **Copy rule:** the May 2011 files include re-dated copies (MOR content of 0508 = 0509 and 0511 = 0523, with long shared runs against 0507 and 0510). Every day sharing a 60-value run that holds at least 10 distinct values with another day is excluded, which removes 6 days. Build and verify implement this rule independently.

## Accepted output

- Source files validated: 3,904
- Days excluded: 45, as follows:
  - 33 below 1,000 values
  - 5 all-missing (June 2010)
  - 1 with modal share of at least 0.80 (2009-11-27, saturated at the cap)
  - 6 copied (2011-05-07/08/09/10/11/23)
- Primary samples: 3,859 days, 2004-01-01..2014-11-16. Per year: 359, 345, 362, 364, 359, 352, 338, 341, 360, 361, 318.
- Primary values: 5,540,383
- Primary bytes: 11,080,766
- Minimum sample: 1,008 values. Median sample: 1,440 values (2,936 days are complete).
- Value range: 0..50,000 m, 49,972 distinct values. The cap 50,000 is 9.4% of all values; the largest modal share kept is 0.763 and the median day's is 0.018.

## Judge checks

- `python3 tools/autocollect/gate.py staging/cloudnet_lindenberg_fd12p_visibility_mor_u16`: PASS, no warnings.
- `bash staging/.../verify.sh`: passed in 51 s. Selftest ok; the copy rule excluded the same 6 days; all 3,859 samples were re-derived byte-exact by the regex decoder, and index fields and manifest totals matched.
- Bytes, checked with stdlib `struct '<H'` on 10 samples and on the full set:
  - Plausible fog-to-clear range.
  - A stable 1 m lattice every year: odd share 0.500-0.501, multiples of 10 at 0.099-0.101 of non-cap values.
  - No quantization changes between the 2004-2006 and 2007-2014 layouts.
  - 15 zero values (3 ppm), negligible.
- Status 102, the flag the builder had no documentation for: across all files its 881,221 values have a median of 20,691 m, cap share 0.106 and 3.2% below 1 km, against 19,542 m, 0.092 and 3.4% for status 100. Across 47,566 status switches the median relative jump is 4%. It behaves as a warning flag on valid readings, consistent with the FD12P hardware-warning alarm digit.
- Copies: I confirmed 0508 == 0509 and 0511 == 0523 by decoding them myself. No 20-value window with at least 15 distinct values is shared between kept days, and no 30-value window repeats within a kept day.
- `build.sh` reads only local files; no credentials are present in any script.
- License page fetched; the statement and its scope are the same as the accepted LD40 raw-files precedent.
- Novelty: `novelty.py --terms` and `--type/--instrument/--archive` show no FD12P or MOR family. `--url` crashes on another recipe's URL, so I checked the `cloudnet.fmi.fi` host by grep: only ceilometer, classification and radar recipes use it. Downstream `appl_visibility` (16-bit) is a 39 KB interpolated hourly km column. The label is downgraded from the builder's `new_quantity` to `new_content_same_modality`.
- Caveats, all acceptable:
  - only 2.4% of the download is kept, with no leaner product available;
  - long runs at the cap on clear days, up to 76% of a day;
  - verify needs about 1.3 GB of RAM.
