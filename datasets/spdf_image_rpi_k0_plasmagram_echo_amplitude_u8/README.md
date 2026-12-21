# IMAGE RPI K0 plasmagrams 2000-2005, uint8 echo amplitude

Native 8-bit echo-amplitude rasters from the Radio Plasma Imager (RPI) on NASA's
IMAGE satellite. RPI was an active radio sounder (3 kHz-3 MHz) in a high-altitude
polar orbit (apogee about 8 Re) that sounded the plasmasphere, the
magnetopause and the polar cap. The data come from the SPDF/CDAWeb key-parameter
product `im_k0_rpi` ("RPI Key Parameters: Plasmagram/Echomap",
doi:10.48322/0kry-rn33). One sample is one sounding (one CDF record): the
`Amplitude[frequency][range]` raster cut to that sounding's own
`NumFreqs x NumRanges` extent, as uint8 codes in 3/4-dB nV/m steps.

- Instrument / product: IMAGE RPI only, `im_k0_rpi` v01 day files only.
- Days: 33 days, about six per year from 2000-05 to 2005-11 (see below), 20,735
  soundings in total (`sources.tsv`).
- Source: `s3://gov-nasa-hdrl-data1/spdf/cdaweb/data/image/rpi/rpi_k0/<year>/`
  (anonymous HTTPS; NASA's HelioCloud mirror of
  `https://spdf.gsfc.nasa.gov/pub/data/image/rpi/rpi_k0/`, listed as an
  AccessURL in the SPASE record; spdf.gsfc.nasa.gov timed out from this network).

## License

CC0-1.0. DataCite `10.48322/0kry-rn33` (this exact product; creators
B. W. Reinisch and I. A. Galkin; publisher SPDF) gives `rightsIdentifier cc0-1.0`.
The SPASE record `spase://NASA/NumericalData/IMAGE/RPI/PT24H` (fetched 2026-12-20)
states, inside the AccessInformation of the product itself: `AccessRights Open`,
`RightsIdentifier CC0-1.0`, "CC0 1.0 Universal is the Creative Commons license
applicable to all publicly available NASA Heliophysics data products".
Acknowledgement requested: the instrument PI (B. W. Reinisch, UMass Lowell) and
NASA's Space Physics Data Facility.

## Day selection

`discover.sh` lists the six year prefixes and `scripts/discover.py` takes, for
each year 2000-2005 and each target date Jan/Mar/May/Jul/Sep/Nov 10, the earliest
day file in `[target, target + 15 days)` whose object size is at least 20 MB,
which skips fragmentary days that hold only a few soundings. IMAGE launched on
2000-03-25 and failed on 2005-12-18, so 2000 has four days, 2005 has five
(no qualifying file near 2005-03-10), and the other years have six each. The 64 KiB headers
of the chosen files give the pinned Amplitude record counts. The spread covers
the orbit's apogee precession (dayside/nightside, north/south) and the sounding
programs that changed over the mission: 2000 programs with 255-256 frequencies x 26
ranges, 2001 programs of 12-151 frequencies x 29-125 ranges, and 2003-2005
programs of 96-256 frequencies x 44-97 ranges.

## Download: ranged fetches only

Every day file is about 60-143 MB, mostly Azimuth/Zenith/DopplerNumber rasters
of the same size as Amplitude. `download.sh` fetches only what the build reads.
`scripts/rpi_k0.py plan` walks the local segment store (CDR -> GDR ->
zVDR chain -> VXR tree -> VVRs of `Epoch`, `NumFreqs`, `NumRanges`, `Frequency`,
`Range`, `Amplitude`) and prints a curl `-K` config for the byte ranges still
missing. curl fetches them in parallel (8 connections), and the loop repeats until
the walk is complete, which takes about 8 rounds per day because the Amplitude
VXR tree is 4 levels deep with one 32,776-byte VVR per record. Segments are stored as
`downloads/<id>/<YYYYMMDD>/seg/<offset>-<length>.bin`. Re-runs keep complete
segments and drop partial ones. Before fetching, each pinned key is HEAD-checked
against its pinned size and S3 ETag. Afterwards `validate` strictly decodes
every day: version 2.6/2.7 layout, variable types and dims, pinned record count,
complete VXR coverage, and the margin outside each sounding's extent must be all
fill. Expected total is about 762 MB, against 2.79 GB for the whole files.

## Format and decode

The files are CDF 2.7 with the v2.6 internal layout (magic `cdf26002 0000ffff`,
big-endian network encoding, 4-byte offsets, row-major, uncompressed).
`scripts/rpi_cdf.py` is a pure-stdlib walker that reads either in plan mode
(it reports missing ranges) or in strict mode (any missing byte, record gap or
overlap, unknown record type, compression or size mismatch is fatal). The writer
pre-allocates VVR blocks beyond MaxRec for small variables (e.g. NumFreqs block
768-1023 in an 848-record file). Records past MaxRec are ignored.
`scripts/selftest_rpi_cdf.py` builds synthetic CDF v2.6 files (two-level nested
VXRs with next chains, one VVR per record interleaved with bytes that must not be
fetched, pre-allocated blocks) and checks plan convergence, exact round trips,
the keep rule and hard failures. It runs at the start of `build.sh`.

Variables used: `Amplitude` CDF_UINT1 [256,128]; `NumFreqs` CDF_INT2 (signed;
the card's "type 12" was wrong); `NumRanges` CDF_UINT1; `Frequency` CDF_REAL4
[256] kHz; `Range` CDF_REAL4 [128] Re; `Epoch` CDF_EPOCH.

## Value semantics and keep rule

`Amplitude` attributes: UNITS `3/4 dBnV/m`, `VALIDMIN 0`, `VALIDMAX 254`,
`FILLVAL 255`. In every record probed, all bytes outside `NumFreqs x NumRanges`
are 255. Build and verify enforce this, and a violation is fatal. **Code 255 is
fill, not saturation** (VALIDMAX is 254). Inside the extent, 255 also appears, as
whole or partial frequency rows without a valid measurement. That fill is
kept in place as the source sentinel so the 2-D geometry is preserved. Rows and
columns are never dropped by content. Code 0 (about 7-15% of values) is the
floor and is kept.

A sounding is kept when all of these hold (decisions in
`filtered/<id>/selection.tsv`):

1. `1 <= NumFreqs <= 256` and `1 <= NumRanges <= 128` (else `bad_extent`);
2. the margin outside the extent is all 255 (else the build fails);
3. Frequency in [3, 3000] kHz and Range in [0, 100] Re on the extent (else
   `axis_fill_or_invalid`);
4. at most 50% of the extent is fill (else `mostly_fill`);
5. the trimmed raster is not constant (else `constant`).

No sounding program is excluded. Probe statistics over all 27,768 soundings of a
denser 44-day trial selection: median extent 7,102 values, 10% quantile 2,875,
and 251 (0.9%) below 1,000 values. The realized distribution is reported in
`filtered/<id>/ingest_stats.json`.

## Output

- `samples/<id>/rpi_k0_echo_amplitude_u8/<YYYYMMDD>_r<record>.u8`: primary,
  raw uint8, row-major `[NumFreqs][NumRanges]` (frequency-major).
- `samples/<id>/rpi_k0_frequency_khz_f32/...f32`: auxiliary per-row frequency.
- `samples/<id>/rpi_k0_virtual_range_re_f32/...f32`: auxiliary per-column range.
- `index/<id>/samples.jsonl`: one row per file, with shape, source key and date,
  record index, Epoch (ISO), sha256, min/max, fill and zero counts.

Azimuth, Zenith and DopplerNumber (separate quantities, and DopplerNumber is
categorical) are not fetched or emitted.

## Realized scope (build 2026-12-20)

- 20,735 soundings decoded from 33 days. 20,062 kept, 601 `mostly_fill`, 72
  `axis_fill_or_invalid`, 0 `bad_extent` or `constant`.
- Primary: 20,062 samples, 139,809,953 bytes (one byte per value). Auxiliary:
  9,358,612 bytes of frequency and 5,599,972 bytes of range.
- Values per sounding: min 490, 5% 1,824, 10% 2,856, median 7,102, 75% and 90%
  10,123, 95% 13,568, max 14,259. 142 soundings (0.7%) are below 1,000 and 16
  below 500. 65 distinct program shapes, the most common being 191x53 (3,769),
  96x53 (2,670), 134x53 (1,578) and 58x125 (1,345).
- Codes: all 256 values occur. The modal code is 0 at 4.75%, and fill (255) is
  1.37% of the stored values. No sample is duplicated.
- Kept soundings per year: 2000 2,159; 2001 4,807; 2002 3,802; 2003 3,076;
  2004 3,385; 2005 2,833.

## Novelty

There is no IMAGE RPI or plasmagram family in `datasets/`, `staging/`,
`attempts/dataset_status.tsv` or `pipeline/candidates.tsv`. The nearest
measurement family is the ISIS-2 topside ionograms
(`spdf_isis2_topside_ionogram_amplitude_u8`), a different instrument (1970s
swept topside sounder, 16-to-8-bit video reduction, fixed 223 range bins) with a
different code scale. The other near families are the ground-based Digisonde
amplitude families (5-bit codes). The scout's Strict v2 probe on 54 trimmed
2001-01-01 plasmagrams put the nearest family at fdist 0.63
(medmnist pathmnist). The gate re-measures this on the realized output.
