# Mars 2020 MEDA PS — RSP2M Barocap raw counts (PS_P_CHANNEL_CH6), uint32

Raw level-0 readout counts of the Vaisala RSP2M-type Barocap pressure
transducer inside the MEDA pressure sensor on NASA's Perseverance rover
(Jezero crater). Source: the NASA PDS Atmospheres Node bundle
`urn:nasa:pds:mars2020_meda`, collection `data_raw_env`. Each sol's pressure
EDR table `WE__<sol>___________ESD_PS__________________J<nn>.CSV` is one
natural record. The kept column is `PS_P_CHANNEL_CH6`, which the PDS4 label
describes as "RSP2M type Barocap". It is logged at about 1 Hz during the
sol's MEDA sessions and sits near 3.02e5–3.04e5 counts (19-bit magnitude).
The counts follow the Martian surface pressure: the seasonal CO2 cycle, the
diurnal thermal tide, and dust-devil pressure drops.

## Scope

- 1,861 sols carry an ESD_PS product (sol 10 has none), one version per sol
  (J01/J02/J03), 9.18 GB in total.
- Selection is fixed in `discover.sh` and `scripts/select_files.py`. The rule
  keeps sols whose label has the standard 13-field schema, a 174-byte header,
  a CH6 description of "RSP2M type Barocap", and at least 1,000 records
  (1,858 sols qualify). They are sorted by sol and every 6th one is taken
  (positions 0, 6, 12, …). This gives **310 files**, 1,509,996,126 bytes and
  14,245,335 records, sols 1–1976, from all 17 sol-range folders.
- `files.tsv` pins the folder, file name, sol, label size, label MD5, record
  count and version of each file.
- The stride exists only to keep the download near 1.5 GB (about 25:1 against
  the kept data). It is not a value-based choice.

## Output

One series, `meda_ps_ch6_rsp2m_barocap_counts_u32`, written to
`samples/<id>/meda_ps_ch6_rsp2m_barocap_counts_u32/sol_<SOL>_J<nn>.u32`. Each
file holds one sol: raw little-endian uint32 values in stored SCLK row order.
Session gaps are left unfilled and nothing is reordered.

Realized build: **302 samples, 13,887,373 values, 55,549,492 bytes**. Each
sample holds 7,704-88,775 values (median 48,096), and the stored counts run
from 301,289 to 304,409. 8 of the 310 sols are skipped, all for `ff/b0` rows:
sols 1, 169, 519, 633, 948, 1568, 1785 and 1885. In the kept sols, 1,155
empty-CH6 rows and 1,400 PCONF-unflagged rows are dropped. There are no
non-monotonic SCLK steps.

## Policy (same in build and verify)

- An empty CH6 field is dropped and counted (these rows have CH1-CH8 all
  empty).
- A row with both `PS_PCONF_1` and `PS_PCONF_2` empty is dropped and counted
  as `pconf_unflagged_rows`. Its configuration was not recorded, so it is
  never assumed to be `ff/a3`. 38 of the 310 files have such rows, 1,401 in
  total and usually 1 per file (up to 496). Their channel values are present
  and look continuous with their neighbours, but the recipe does not use them.
- A whole sol is skipped, and its reason recorded in `ingest_stats.json`, if
  any of these holds:
  - any row has `PS_PCONF_1/PS_PCONF_2` set to anything other than `ff/a3`.
    A row with only one flag empty counts as another configuration. In
    practice, the only other configuration seen is `ff/b0`. It covers
    1,850 of the 2,330 rows in commissioning sol 1 and 3,722-12,267 rows in
    the 7 other skipped sols.
  - fewer than 1,000 values remain.
  - one value fills 80% or more of the sample.
- The following are fatal: a wrong header, field count or record count, a
  non-CRLF record, a CH6 that is not an unsigned decimal or exceeds 2^32−1,
  or a size or MD5 mismatch.

## Exclusions

- CH1 and CH8 change meaning with the transducer selection, so they are
  excluded.
- CH2, CH3 and CH7 are reference capacitors, and CH4 and CH5 are the
  Thermocap.
- Timestamps and configuration flags are not collected.
- Other MEDA sensors (ATS, RDS, RHS, TIRS, WS, ENG) are not collected as
  siblings.
- No calibration to pascal is applied.

## Scripts

- `download.sh` runs a synthetic self-test and a liveness probe. It then
  fetches into resumable `.part` files (`curl -C -`, stall-based abort, 4 in
  parallel) and promotes each one at its pinned size. Last, it checks label
  MD5s and runs a full semantic parse.
- `build.sh` writes the samples, `index/<id>/samples.jsonl` and
  `filtered/<id>/ingest_stats.json`. Each index row carries min, max and
  distinct counts taken from the stored uint32, plus the sample SHA-256.
- `verify.sh` is an independent csv-module parser. It re-applies the policy,
  rebuilds the samples with `array('I')` and compares them byte for byte. It
  re-checks the index, the stats and the manifest totals, and rejects
  constant or degenerate samples.
- `discover.sh <scratch>` re-runs the resolution: it walks the listings,
  fetches the labels, and writes `files.tsv` to the scratch directory.

## License

The NASA science data license (https://science.data.nasa.gov/about/license)
puts data from NASA-led missions under CC0 unless a file is marked with a
restrictive notice, and these labels carry none. MEDA is a contributed
instrument (CAB, INTA-CSIC) on the NASA/JPL Mars 2020 mission. Cite the PDS
MEDA bundle and Rodriguez-Manfredi et al. (2021), Space Sci Rev 217:48.
