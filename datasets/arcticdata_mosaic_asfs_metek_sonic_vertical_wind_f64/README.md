# MOSAiC ASFS 20 Hz Metek sonic-anemometer vertical wind (float64)

Whole-day 20 Hz vertical wind `w` (`metek_z`, m/s) from the Metek uSonic-3
Cage MP sonic anemometers on the three NOAA PSL / CIRES Atmospheric Surface
Flux Stations (ASFS30, ASFS40, ASFS50) deployed on drifting central-Arctic sea
ice during MOSAiC, Oct 2019 to Oct 2020. One sample per Level-1 "fast"
station-day netCDF-4 file; 48 files, 16 evenly spaced per station.

- Source: NSF Arctic Data Center, Level-1 Raw packages
  [doi:10.18739/A20C4SM1J](https://arcticdata.io/catalog/view/doi:10.18739/A20C4SM1J) (ASFS30),
  [doi:10.18739/A2CJ87M7G](https://arcticdata.io/catalog/view/doi:10.18739/A2CJ87M7G) (ASFS40),
  [doi:10.18739/A2445HD46](https://arcticdata.io/catalog/view/doi:10.18739/A2445HD46) (ASFS50).
- License: CC0 1.0. All three EMLs have intellectualRights "This work is
  dedicated to the public domain under the Creative Commons Universal 1.0
  Public Domain Dedication." `download.sh` pins each EML by size + SHA-256
  and re-checks this sentence.

## Output

| series | samples | values | bytes |
|---|---|---|---|
| `asfs_metek_z_20hz_f64` (primary, native float64 LE) | 48 | 81,708,720 | 653,669,760 |

Per station-day: 1.60-1.73 M values (logger record count; nominal 20 Hz x
86,400 = 1.728 M). One short file is included: ASFS50 2020-04-28, with 1,119,011
records. It is larger than 60 MB and is kept whole, as a natural file.

## Material

- Values are the stored doubles, bit-exact. They are 0.001 m/s decimal sonic
  readings stored as full-mantissa doubles in unrounded product form (e.g.
  `0.28600000000000003`). About 75% equal `round(v, 3)` exactly and about 1% are
  float32-exact. Float64 is the source's stored width, not a widening.
- Level 1 is raw logger output. About every 100th record (index ≡ 99 mod 100)
  is a `-9999` singleton or a non-wind value (≈350-360, 106, occasionally
  ~1e22-1e26). These are kept in stored order. Fill (`-9999`) is about 0.01-0.3%
  per day, and `|w| > 30 m/s` "glitches" are about 0.001-0.03% per day. Both
  are counted per sample in `samples.jsonl` (`fill_*`, `glitch_*`), and the
  index `min`/`max` are computed over the stored non-fill doubles, so `max`
  often reflects a glitch.
- Sonic height (file attribute) is 3.3 m on the first deployment days and
  3.8 m afterwards. It is recorded per sample (`sonic_height`). Instrument,
  cadence, quantity, units and lattice are identical.

Not included: `metek_x`/`metek_y` (symmetric horizontal siblings),
`metek_T`, the status integers, the Licor 7500-DS gas variables, the 1-min
"slow" files, and the Met City 10 m tower package (doi:10.18739/A2VM42Z5F).

## How it works

1. `discover.sh` (authoring only) lists the packages via Solr. It keeps the
   fast files larger than 60 MB (228 / 140 / 229 days) and picks 16 evenly
   spaced days per station. It then range-reads only the HDF5 metadata to
   resolve `metek_z` **by name**: superblock v0 → root object header v2 →
   Link Info → fractal heap + v2 B-tree name index, with the lookup3 name
   hashes checked. It walks the v1 chunk B-tree and pins the exact byte ranges
   needed (3-5 per file, ~11.8 MB) in `days.tsv`, together with each object's
   size and SHA-256, the value count, the chunk count and bytes, and a SHA-256
   of the chunk index. A target day is replaced by the nearest unused day when
   more than 2% of its compressed chunks are < 1 KB (long constant/fill runs,
   i.e. sonic off) or when its layout deviates. This happened for 20191007 at
   ASFS30 and ASFS40.
2. `download.sh` fetches and checks the EMLs and the Solr listings. It then
   fetches each pinned range with explicit HTTP Range GETs (206 + matching
   Content-Range required, manual resume, stall-based timeouts) and re-parses
   and fully decodes each day (`check-file`).
3. `build.sh` re-parses each day from its local ranges and checks every pin.
   It inflates and unshuffles each 512-element chunk, trims to `len(time)`, and
   writes `samples/<id>/asfs_metek_z_20hz_f64/<file stem>.metek_z.f64le.bin`
   plus `index/<id>/samples.jsonl`.
4. `verify.sh` re-decodes with an independent path (streaming zlib +
   per-element gather) and compares bytes. It recomputes every index
   statistic and enforces the same missing-value policy (fill ≤ 5%,
   glitches ≤ 1% per day). It also rejects degenerate output (< 1000 distinct
   plausible values, std < 0.01 m/s, |mean| ≥ 2 m/s), and checks the manifest
   totals and station coverage.

The parser `scripts/hdf5lite.py` is pure stdlib. Every run self-tests it on a
synthetic HDF5 file with the same structures (dense links, fractal heap, v2
B-tree, shuffle+deflate chunks with a partial last chunk, v1 B-tree) and on
the lookup3 known answers.

Download: 566,915,558 bytes of ranges plus about 2 MB of metadata.
