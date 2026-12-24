# Hinode SOT/BFI level-0 Ca II H frames (int16)

Whole 2048 x 1024 raw level-0 frames of the Sun in the Ca II H line (396.85 nm), taken by
the Hinode Solar Optical Telescope Broadband Filter Imager. The files come from the SDAC
holdings in the anonymous NASA GSFC HelioCloud bucket
(`gov-nasa-hdrl-data1/sdac/hinode/sot/level0/`). Each sample is one exposure, byte-swapped
to little-endian int16 and otherwise unchanged.

## Selection

- Calendar rule: on the 1st and 15th of each month from 2008-01 to 2016-03, take the first
  frame of the day, in time order, that passes the header regime. `discover.sh` resolved the
  frames on 2026-12-24: 141 days yielded one, out of 198 grid days, 169 of which had
  candidates. It reads at most 192 headers per day. `discover_report.json` has the per-day
  record. FG data in the bucket stop in February 2016.
- Header regime (one camera and compression setting):
  - INSTRUME `SOT/WB`, OBS_TYPE `FG (simple)`, WAVE `Ca II H line`, DARKFLAG 0, shuttered.
  - Full CCD field (FGCCDIX 0..4095, FGCCDIY 0..2047) with 2x2 onboard camera summing
    (CAMSSUM = CAMPSUM = 2).
  - EXPTIME 0.2048 s, CAMGAIN 2, CAMAMP 0.
  - BITCOMP1 6, IMGCOMP1 7, QTABLE1 3, PERCENTD 100.
  - No BZERO, BSCALE or BLANK; SAA and HLZ not `IN`.
- Data regime, applied in build and re-derived in verify (frames that fail are dropped):
  - at least 256 distinct values, dominant value at most 5%, zeros at most 0.1%;
  - no negative values, median at least 200 DN, no constant rows.
- Realized build (2026-12-24): 140 of the 141 pinned frames are kept, 587,202,560 bytes.
  `FG20111015_103932.0.fits` (limb pointing, XCEN 900; 18.6% of pixels sit on the off-limb
  190 DN pedestal) fails the dominant-value rule and is dropped. 139 of the kept frames are
  disk-centre synoptic pointings; 2008-03..2016-02, 9 calendar years.

### Departure from the screener note on summing

The screener asked to "reject 2x2 summed frames". However, the screener's own probe frame
(`FG20080315_120048.5.fits`) is itself 2x2-summed (CAMSSUM = CAMPSUM = 2, full field).

A header survey of 6 frames per day on the same calendar grid read 353 Ca II H headers of
2048 x 1024 frames:

- 330 are 2x2-summed full-field frames.
- 23 are unsummed half-field frames (FGCCDIX 1536..2559). These are almost all from
  2006-2007, carry no PERCENTD keyword, and mix QTABLE 1/2/3/6 and three exposure times.
  Only 4 of them (2013) have PERCENTD = 100.

The unsummed variant therefore cannot form a coherent family of about 100 frames. The recipe
keeps the screener's real requirement, a single summing value, and pins the dominant summed
regime. The QTABLE1 2 and 7 regimes are about as common as QTABLE1 3. They are excluded,
not mixed in.

## Pre-check

Seven regime frames (2008-2014) were checked with `zlsim.py gate` (Strict v2) before
authoring. The verdict was OK, not redundant:

- The nearest family was `darpa_ih_bbswir_ingaas_frames_u16`: fdist 0.177, d_bf 0.19,
  c_top3 0.19.
- best_bf was 2.77, with `zl.delta_int` as the top operation.
- The production gap was -4.98%.

TRACE 171 and IRIS were not among the ten nearest neighbours.

## Layout and conversion

Each source file is 4,216,320 bytes:

| Offset (bytes) | Content |
|---|---|
| 0 | primary header, 5 blocks of 2,880 bytes |
| 14,400 | 2048 x 1024 big-endian int16 image |
| 4,208,704 | zero padding |
| 4,210,560 | `DUMP` extension: 1 header block and 1 data block (560-byte onboard packet dump) |

`build.py` copies the image unchanged, only byte-swapped, to
`samples/<id>/hinode_sot_bfi_caiih_l0_frame_dn_i16/<stem>.i16`, giving 4,194,304 bytes per
sample. The DUMP extension is dropped.

## Scripts

- `discover.sh` / `scripts/discover.py`: used only when authoring. They list the bucket,
  range-read headers, and write `sources.tsv` and `discover_report.json`.
- `download.sh`: fetches the pinned files with curl. Each file is resumable (`-C -`) and
  bounded by a stall limit. It enforces size, MD5 = ETag, layout, header regime and pins
  through `scripts/check_payload.py`. It also fetches three rights pages, best effort.
- `build.sh`: runs `scripts/selftest.py` (synthetic FITS through both parsers), then
  `scripts/build.py`.
- `verify.sh`: runs `scripts/verify.py`, an independent card walker and decoder. It
  re-derives the selection, byte-compares every sample, and checks the index fields,
  manifest totals and scope (at least 100 samples, at least 7 years).

## Rights

Hinode open data policy, as stated by Hinode Europe: "There is no restriction on the use of
the observations, but the Hinode Team has some requests. Papers based on Hinode data should
include an appropriate acknowledgement." The NAOJ data-user instructions and the NASA SMD
open-data policy cover the hosting. This is the same basis as the accepted Hinode SOT/SP and
EIS recipes. Use the Hinode acknowledgement given in `manifest.toml`.
