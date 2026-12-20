# NASA GOLD L1A Channel-A dayside disk-scan photon lists: per-photon X (spectral) pixel, uint16

GOLD (Global-scale Observations of the Limb and Disk) is a far-ultraviolet imaging
spectrograph hosted on the geostationary SES-14 satellite. It is a NASA Heliophysics
Explorer mission of opportunity. Its Level-1A products are raw photon lists: one
netCDF4 file per channel per minute, holding for every detected photon its time,
detector X and Y address (12-bit delay-line MCP, 0..4095) and pulse height.

This recipe collects **Event_X**, the detector X address of every photon, from
**Channel A** only, and only during **dayside Earth-disk scans**. One sample is one
L1A one-minute file: all photons of that minute in arrival order, as native
little-endian uint16.

- X is the dispersion axis. Its histogram is the dayside airglow spectrum
  (OI 135.6 nm, N2 LBH bands), multi-peaked over roughly 1,700-2,300 distinct
  addresses per minute. Y, the spatial axis along the slit, has a smooth profile. It is
  the symmetric sibling and is deliberately not emitted, nor are pulse height and time.
- X = 0 (0.3-32% of photons per minute in the realized build) and X = 1 are mostly paired with Y = 4095 and low pulse height.
  They are the detector's unresolved/overflow event address. The files have no per-photon
  validity flag, so these photons are kept unchanged, not filtered.

## Source and rights

- Anonymous NASA GSFC HelioCloud bucket `gov-nasa-hdrl-data1`, the CDAWeb mirror
  `spdf/cdaweb/data/gold/level1a/YYYY/DDD/`. Objects are single-part, so the ETag is
  the content MD5. spdf.gsfc.nasa.gov itself was timing out on 2026-12-20.
- License CC0-1.0 per the NASA Science Data Licenses page: "Unless the data file is
  marked with a restrictive notice or license, data that is provided from a NASA-led
  mission ... are licensed as Creative Commons Zero." The files' only usage attribute
  is `Rules_of_Use = 'Public Data for Scientific Use'`, which is not a restrictive
  notice. The SPASE GOLD L1C record also lists CC0-1.0. Details are in `manifest.toml`.

## Selection (pinned in `sources.tsv`, resolved by `discover.sh`)

- 120 days evenly spaced from 2021-03-01 to 2026-05-31. Channel A was off or produced
  empty files from 2018-10 to early 2021, while Channel B carried the scans. The
  level1a tree ends at 2026 DOY 153.
- On each day, a "scan run" is at least 8 consecutive CHA minutes with files over 2 MB,
  starting between 10:00 and 18:59 UT. The recipe takes run number `day_index mod n_runs`
  and pins its middle minute, which rotates through UT hours and the scanned hemisphere.
- Regime test, applied in build and independently in verify: every packet in the
  minute must have `Obs_Type == 1` (dayside disk scan) and `Slit_Position == 6`, and
  the file's `Channel_ID` must be 0. A pinned minute that fails is excluded and listed
  in `filtered/<id>/build_report.json`. Authoring probes mapped the codes: 1 = dayside
  disk scan, 8 = night scan (slit 12), 3 = stellar occultation (slit 0), 0 = idle;
  2/5/12 are other short items.
- **Why 120 and not 400+ minutes:** a dayside disk-scan minute holds 0.76-5.3 M photons,
  i.e. 1.5-10.7 MB of uint16. That is far more than the ~0.11 M photons of the night
  minute behind the scout's estimate. 400 minutes would give about 1.2-1.5 GB of
  primary output, above the protocol's 1,000,000,000-byte cap on primary output.
  120 pinned minutes (113 after the regime test) give 0.39 GB from a 762 MB download, and sample whole days across
  5+ years.

## Decode

`scripts/h5lite.py` is a pure-stdlib HDF5 walker. It is copied unchanged from
`datasets/noaa_goes16_glm_lcfa_event_energy_u16`, which got it from the NOAA CDR
recipes. It handles superblock v0, v2 object headers, dense links and attributes, and
v1 chunk B-trees. `scripts/gold_l1a.py` finds `Event_X` by its netCDF name, then inflates
and unshuffles each 15,358-photon chunk in reverse pipeline order. It honours filter
masks, requires a dense chunk lattice and exact deflate stream ends, and drops the
padding of the last chunk. Cross-checks: decoded length = dataspace =
`sum(Total_Packet_Events)`; no `_FillValue` 65535; max <= 4095.

## Scripts

| script | role |
|---|---|
| `discover.sh` / `scripts/discover.py` | authoring only: S3 listing -> `sources.tsv` |
| `download.sh` | resumable curl of the 120 pinned keys; size, MD5 and GOLD-structure check (`scripts/check_payload.py`); license page as evidence |
| `build.sh` | `scripts/selftest.py` (synthetic chunked shuffle+deflate HDF5 fragment through both decoders), then `scripts/build.py` |
| `verify.sh` | `scripts/verify.py`: own message decoder, B-tree walk, inflate and unshuffle; byte-compare, regime, index, degeneracy, scope and manifest totals |

Outputs: `samples/<id>/gold_cha_event_x_pixel_u16/<L1A stem>.u16le.bin` and
`index/<id>/samples.jsonl`.

Realized build (2026-12-20): 113 samples, 193,144,184 photons, 386,288,368 bytes.
Seven of the 120 pinned minutes failed the regime test and are excluded (listed in
`filtered/<id>/build_report.json`): 2021-060 10:14 (Obs_Type 3), 2022-066 10:49 (0),
2023-119 15:56 (0), 2025-049 10:13 (0/3/12), 2025-097 15:03 (0), 2025-129 18:35 (2),
2026-022 18:34 (0/2). Samples per year: 2021 18, 2022 22, 2023 22, 2024 22, 2025 20,
2026 9. verify.sh enforces that the manifest totals equal the realized output.
