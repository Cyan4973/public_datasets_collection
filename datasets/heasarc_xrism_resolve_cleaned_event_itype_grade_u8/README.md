# XRISM Resolve cleaned event lists: per-event pulse grade ITYPE (uint8)

One sample = one public XRISM observation's pipeline-cleaned Resolve event list
(`xa<obsid>rsl_p0px1000_cl.evt.gz`, EVENTS BINTABLE, DATAMODE `PX_NORMAL`,
filter OPEN), reduced to its `ITYPE` column: the onboard event grade of every
X-ray event, one byte per event, in stored row (TIME) order.

| code | grade | meaning |
|---|---|---|
| 0 | Hp | high-resolution primary (no neighbouring pulse on the pixel within the long window) |
| 1 | Mp | mid-resolution primary (next pulse arrives within the mid window) |
| 2 | Ms | mid-resolution secondary (follows a preceding pulse closely) |
| 3 | Lp | low-resolution primary |
| 4 | Ls | low-resolution secondary |
| 5-7 | BL / EL / -- | baseline, lost, rejected (not expected in cleaned files; allowed by the decoder) |

The code is an ordinal energy-resolution class, set on board by the pulse
shape processor from the time separation between consecutive pulses on the
same TES pixel. It reflects per-pixel pulse spacing (count rate, bursts of
secondaries after primaries), not photon energy. Measured per-sample shares
in this build fall into three regimes:

- Long, high-count observations of extended or moderately bright targets are
  92-97 % Hp, with rare Lp/Ls (Perseus calibration pointings, PKS 0745-19,
  SS433 at 93.7 % Hp over 624,668 events).
- Bright point sources have a broad mix with large Mp/Ms fractions from close
  pulse pairs. Examples: Circinus X-1 (201036010) is 32 % Hp, 11 % Mp,
  22 % Ms, 5 % Lp, 30 % Ls; GX 5-1, the Cyg X-2 offset pointings and
  Cygnus X-1 (300049010) are 30-39 % Hp.
- Short, low-count observations (a few thousand events) often have about
  40-55 % Hp and 40-50 % Ls but almost no Mp/Ms. Examples: Abell2319_BS,
  Cygnus_X-1_BS (000108000, 48 % Hp, 44 % Ls), Z Cam, SN2024iss and
  Cygnus Loop. The recipe does not interpret this, but in these files the
  low-resolution grades are not pile-up from the target. The plausible cause
  is background or crosstalk events that the cleaned product keeps.

Overall, the per-sample Hp share has quartiles 0.66 / 0.82 / 0.93. Hp share
correlates with log(row count) at r = 0.64.

## Source and selection

- Archive: HEASARC XRISM mirror, <https://heasarc.gsfc.nasa.gov/FTP/xrism/data/obs/>
  (NASA distribution of ISAS/JAXA DARTS `darts:xrism-data`,
  <https://darts.isas.jaxa.jp/en/datasets/darts:xrism-data>).
- `discover.sh` (run 2026-12-22) lists `obs/0..9/`, then every observation's
  `resolve/event_cl/`. Of the 499 obsids, 487 have an `event_cl/` directory.
  Of these, 342 have a public `p0px1000_cl` file, 104 have only proprietary
  `*.gpg` files, and 41 have no `p0px1000` cleaned file (only px5000, px0000
  or px3000 products). Those other products are never substituted.
- Eligible files have a listed size from 0.2 MB to 40 MB: 267 files.
  - Above 40 MB (34 files) are very bright sources. At 150 bytes per row they
    would multiply the download for little extra signal.
  - Below 0.2 MB (41 files) are calibration or engineering slices with tens to
    about 1000 events, for example 001003010 `RESOLVE_THERM2_S` with 62 rows.
- The whole eligible population is taken (`discover.sh` default `K=all`),
  sorted by obsid. Per obs directory: 0: 50, 1: 29, 2: 136, 3: 47, 9: 5.
  Directory 4 is entirely proprietary.
- Each chosen file is header-screened from a 128 KiB range GET before it is
  pinned: XRISM/RESOLVE, matching OBS_ID, an EVENTS PX_NORMAL BINTABLE, an
  unscaled `1B` ITYPE column, and NAXIS2 >= 1000. A file that fails is
  excluded at discovery time, written to the discovery work dir's
  `excluded.tsv` with its reason, and must be listed here;
  download.sh never drops a file silently. On 2026-12-22 all 267 files
  passed, so **no file is excluded**. Selection never looks at the grade mix.
- `sources.tsv` pins each file's obsid, path, Content-Length and Last-Modified.
  The 267 files total 1,678,517,669 bytes, from 0.23 MB to 41.2 MB each
  (Last-Modified 2024-10-04 to 2026-12-19).

## Conversion

1. Inflate the whole `.evt.gz`. Multi-member gzip is followed; a truncated
   file is fatal.
2. Walk the FITS HDUs (2880-byte blocks) and locate `EXTNAME = 'EVENTS'`.
   There must be exactly one.
3. Compute column byte offsets from `TFORM1..TFORMn` in number order: D 8,
   J 4, I 2, E 4, B 1, A 1, nX ceil(n/8). `TFORM21` appears late in the
   header, so card order is not used. The widths must sum to NAXIS1 (150).
   `ITYPE` must be `1B` with no TZERO/TSCAL. Its offset is computed, not
   hardcoded; it is 45 in PROCVER 03.00 files.
4. Slice `table[offset::NAXIS1]`. The result must be exactly NAXIS2 values,
   NAXIS2 must be at least 1000, and every value must be <= 7.
5. Write the bytes unchanged to `samples/<id>/xrism_resolve_itype_u8/<obsid>.u8`.
   No byte swap is needed for u8. No row is filtered or reordered.

`build.sh` runs a synthetic-FITS self-test first. That test covers
out-of-order TFORM cards, X bit columns, bare `I`, the GTI HDU, multi-member
and truncated gzip, and every rejection rule. Per-observation provenance
(OBJECT, DATE-OBS, PROCVER, FILTER, NAXIS1/2, ITYPE offset, TIME-sorted flag,
grade counts, modal share, entropy) goes to `filtered/<id>/selection.tsv`.

`verify.sh` uses its own streaming `gzip.GzipFile` and regex card walker; it
does not import the build parser. It re-derives every sample and
byte-compares it, and re-checks the index fields, `selection.tsv`, download
sizes, `SHA256SUMS`, duplicate samples, the code range, and the rule of at
least 2 distinct codes per sample. It also checks the floors and the
manifest totals.

## Expected shape and caveats

- Realized build (2026-12-22): 267 samples (193 distinct OBJECT names),
  24,640,648 values = 24,640,648 bytes. PROCVER 03.00 (187), 03.02 (46),
  03.03 (34). All files have NAXIS1 150, ITYPE at offset 45 and FILTER OPEN.
  Rows per sample: min 1,812 (000153300 Abell2319_BS), median 40,307,
  max 624,668 (300041010 SS433).
- Overall grade counts: Hp 20,937,420 (85.0 %), Mp 604,759, Ms 788,785,
  Lp 500,259, Ls 1,809,425. Codes 5-7 never occur. Faint files are kept
  even though they raise the Hp share, and no other column is mixed in.
- The alphabet is small (codes 0-4). Per-sample zero-order entropy runs from
  0.23 to 2.10 bits, and modal share from 0.32 to 0.97.
  - Hp is the modal code in 263 samples. In the other 4, Ls is modal: Z Cam,
    Cyg_X-2_1p8_225, and two Abell2319_BS pointings.
  - 139 samples are at least 80 % Hp, and 91 are at least 90 % Hp.
  - The Hp dominance is the real grade distribution of extended and
    moderately bright targets. It is not an artefact of the selection.
- Every sample is in non-decreasing TIME order as stored (checked and
  recorded in `selection.tsv`).

## License

ISAS/JAXA Data Policy, <https://www.isas.jaxa.jp/en/researchers/data-policy/>
(section 6). The policy follows the Government of Japan Standard Terms of
Use 2.0 and states it is compatible with CC BY 4.0:

> In principle, open data can be used free of charge, either for commercial
> or non-commercial purposes. They may be copied, forwarded or modified.

Attribution: "XRISM data provided by ISAS/JAXA (DARTS darts:xrism-data,
XRISM Project Team), distributed by HEASARC/GSFC/NASA." Origin: ISAS/JAXA.

**Modification statement**, required by the policy ("When the data are
modified, please indicate the fact that the data were modified, and describe
what kind of modification was made"): these samples are modified ISAS/JAXA
data. Only one column (`ITYPE`, one byte per event) of the EVENTS table is
extracted from each FITS file and written as raw bytes. Values, row order and
row count are unchanged; all other columns and HDUs are discarded.

## Scripts

- `discover.sh`, `scripts/discover.py`: re-derive `sources.tsv`. These are
  documentation and are not part of the download path.
- `download.sh`: fetches the 267 pinned files with resumable curl. It
  enforces the pinned size and Last-Modified and validates each file
  semantically (`scripts/xrism_cl.py check`), then writes `SHA256SUMS`.
- `build.sh`, `scripts/build.py`, `scripts/xrism_cl.py`: extraction.
- `verify.sh`, `scripts/verify_cl.py`: independent re-derivation.
