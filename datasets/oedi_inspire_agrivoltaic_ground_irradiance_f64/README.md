# NREL InSPIRE U.S. Agrivoltaics Ground Irradiance (configuration 01, float64)

Simulated hourly ground-level irradiance (W/m2) under a ground-mounted
agrivoltaic PV array, at 10 positions across the inter-row space, for one
full simulated year (2001 NSRDB weather, 8760 h) per NSRDB grid point.
Source: NREL InSPIRE "U.S. Agrivoltaics Irradiance Database" v1.0, OEDI
submission 8568 (DOI 10.25984/3363762), hosted as zarr v2 stores on the public
OEDI S3 data lake.

## License

CC BY 4.0. The OEDI submission page's JSON-LD declares
`"license": "https://creativecommons.org/licenses/by/4.0/"` and its license
badge links to the same deed; the submission's only data resource is
`s3://oedi-data-lake/inspire/agrivoltaics_irradiance/`. Attribute NREL /
InSPIRE and cite the DOI.

## What is collected

- Store: `inspire/agrivoltaics_irradiance/v1.0/configuration_01.zarr`
  (one PV array geometry). The other 10 configurations are deliberately not
  mixed in.
- Variable: `ground_irradiance` only, `<f8`, shape `[523385 gid, 8760 time,
  10 distance]`, chunks `[40, 8760, 10]`, Blosc1 LZ4 clevel 5 with byte
  shuffle, fill NaN. The store's other variables (NSRDB inputs `ghi`, `dni`,
  `dhi`, `temp_air`, ...; SAM outputs `poa_front`, `celltemp`, ...) are
  excluded.
- Selection: the store has 13,085 chunks (165.5 GB). The recipe takes 12 chunks
  at a fixed stride, `k = 545 + 1090*i` for `i = 0..11`, which spans the whole gid
  range (NSRDB gids 157,188 to about 1,174,000). That gives 480 grid points and
  151.7 MB of download. Every chunk object in the store is 12.4-12.9 MB except
  the padded edge chunk, so none of the selected chunks is fill-only.
- Natural record: one gid. Its `[8760, 10]` C-order float64 slab (87,600
  values, 700,800 bytes) is written unchanged, without transposing, to
  `samples/<id>/ground_irradiance_f64/gid_<nsrdb_gid>.bin`. Each hour is a
  10-point across-row shading profile.
- Gid names come from the store's `gid` coordinate array (8 small chunks, also
  pinned). That array is used only for naming and the index; it is not
  emitted as a series.

Realized scope: 480 samples, 336,384,000 bytes (42,048,000 float64 values).
No gid in the 12 pinned chunks contained any NaN, so none was dropped.
There are no negative values. The overall zero fraction is 0.516 (per gid
0.508-0.524). The gids run from 157,188 to 1,174,398.

## Missing values and zeros

- A gid that contains any NaN is excluded entirely, whether it is all-NaN
  fill or only partly NaN. Infinities are fatal. `verify.sh` re-applies the
  same rule.
- Night-time hours are exact `0.0` across all 10 positions. In probed data
  they are about 52% of the values per gid (0.517-0.523 in chunk 0). This is
  real model output: the sun is below the horizon about half the year
  everywhere. The zeros are kept, not stripped, because stripping them would
  break the fixed `[8760, 10]` time lattice. Each index row records the gid's
  `zero_fraction`, and verify requires it to lie between 0.2 and 0.8.

## Width honesty

Daytime values use the full binary64 mantissa. In chunk 0 (40 gids, about
1.67 M nonzero values), no nonzero value is float32-exact and none has its
low 29 mantissa bits all zero. Nearly every daytime value in a gid is
distinct (about 41,800 distinct of about 41,900 nonzero values). `verify.sh`
re-checks this on 4,000 nonzero values per sample and fails if more than 1%
look float32-promoted.

## Decoding

`scripts/blosc_lz4.py` is a pure-stdlib decoder for Blosc1 frames:

- It parses the 16-byte header, the block-offset table, and per block either
  8 byte streams or 1 stream. Each stream is a u32 csize followed by an LZ4
  block, or the raw bytes when csize equals the stream length.
- It then applies the inverse byte shuffle and handles memcpyed frames.
- The final block is shorter than blocksize (769,024 of 1,048,576 bytes), and
  this store's writer leaves it **unsplit**. The decoder therefore accepts
  whichever layout consumes the block's byte range exactly.
- Header `nbytes` and `cbytes` are checked against the expected chunk size and
  the file length.

It was self-tested on these inputs:

- raw LZ4 blocks produced by the `lz4` CLI (levels 1 and 12; random,
  run-length, periodic, and float-like data);
- 61 synthetic Blosc frames covering split and unsplit blocks, shuffle and no
  shuffle, raw (incompressible) streams, an unsplit short final block, and a
  memcpyed frame;
- truncated frames, which are rejected;
- a real full chunk (`0.0.0`, 28,032,000 bytes decoded), which gave plausible
  irradiance between 0 and about 1,060 W/m2.

As an independent cross-check during the build phase, chunks 545, 7085 and
12535 (120 gids) were also decoded with the system `lz4` CLI:

- each Blosc LZ4 stream was wrapped in an LZ4 frame, decoded, and then
  byte-unshuffled;
- the decoded bytes matched every emitted sample's SHA-256;
- all chunks had header flags `0x21` (LZ4 with byte shuffle) and 27 blocks.

The values are also physically plausible:

- the annual mean across the 10 positions has a symmetric, mid-row-peaked
  profile, for example 63 / 84 / 110 / 128 / 139 / 139 / 131 / 114 / 89 / 66
  W/m2;
- no daylight hour has all 10 positions equal;
- days have a diurnal envelope.

A single sample compresses about 2.2x with `zstd -19` (700,800 to 319,817 B)
and 2.27x with `xz -9`, mostly from the night zeros.

## Scripts

- `download.sh` runs a one-byte liveness GET, then fetches the 22 objects in
  `sources.tsv` with `curl -C - --speed-limit 1024 --speed-time 120` (no
  `--max-time` on bulk files). It then checks:
  - each object's exact size and its S3 ETag (MD5, or multipart MD5 with
    8 MiB parts, via `scripts/s3_etag.py`);
  - the pinned SHA-256 of the metadata and gid chunks;
  - semantically, that the `.zarray` layout still matches and that every
    chunk header is Blosc v2/LZ4, typesize 8, with nbytes 28,032,000.

  SHA-256 of each file is recorded in `download_plan.tsv`.
- `build.sh` decodes the chunks and emits the samples, `samples.jsonl` (with
  `nsrdb_gid`, `zarr_row`, `source_chunk`, `zero_fraction`, `min`, `max`,
  `sha256`), and `filtered/<id>/build_stats.json`.
- `verify.sh` re-decodes every chunk independently and re-applies the NaN
  policy. It checks that the sample set and the per-file SHA-256 match, along
  with the index typing, min/max, and zero fraction, and that the manifest
  totals equal the realized output. It also rejects:
  - duplicate samples;
  - degenerate samples: constant, max below 100 W/m2, fewer than 50% distinct
    daytime values, or identical values across all 10 positions;
  - float32-promoted data.

## Novelty and caveats

- `novelty.py`: no recipe, registry entry, ledger entry, or downstream family
  covers agrivoltaic or under-array irradiance. The only other recipe on the
  same host is `nrel_resstock2021_state_enduse_load_profiles_f64`, a different
  OEDI dataset (building load profiles). The existing irradiance-like
  families are NASA POWER daily point fluxes (decimal-rounded reanalysis) and
  GOES XRS solar X-ray flux. Neither is a simulated under-panel field with a
  spatial inner axis.
- This is simulation output derived from NSRDB weather, not a measurement.
  The emitted quantity is the simulated ground-irradiance product, not a copy
  of the NSRDB inputs.
- Gid-to-latitude/longitude mapping is not in this store and is not needed
  for the payload.
- Breadth risk: full-mantissa simulated f64 has been judged redundant before.
  The mitigating structure is the large share of exact zeros, the 10-wide
  spatial inner axis, and the diurnal envelopes.
