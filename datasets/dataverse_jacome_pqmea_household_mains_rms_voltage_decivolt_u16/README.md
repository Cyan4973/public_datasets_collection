# PQMEA household outlet RMS mains voltage (uint16 decivolts)

Source: Jacome, Veronica (UC Berkeley), *Voltage Data for Households*,
Harvard Dataverse, doi:10.7910/DVN/MPT2OJ, version 2.0 (released
2019-05-31). License: **CC0 1.0**, from the Dataverse
`latestVersion.license` field (`rightsIdentifier = CC0-1.0`). `download.sh`
and `build.sh` re-check it on every run.

Dataset description: "Voltage data at households in Power Quality and
Modern Energy for All Study. Columns include: id, datetime, frequency (hz),
voltage (volt), timestamp, MACaddress". The associated paper is Jacome et
al., *Power quality and modern energy for all*, PNAS 2019. The dataset page
does not name the country, so this recipe makes no location claim.

## Resource

| file id | file | size (bytes) | MD5 | SHA-256 |
|---|---|---|---|---|
| 3436718 | `householdvoltage.csv` (text/csv) | 265,990,142 | `62325ed21f015342eca79138ca80de38` | `2c25c616e709310d0080c2567fc1338dd48be3c7d1ba1838adee495902a481c1` |

`api/access/datafile/3436718` 303-redirects to a presigned S3 URL, so every
attempt starts again from the access URL and resumes the `.part` file with
`curl -C -` (stall detection, no hard timeout). `download.sh` checks the
dataset JSON (version, license, file pins), then the exact size, the MD5,
the pinned SHA-256 (recorded from the first verified fetch, 2026-12-21) and
the shape of the first line.

## File format (full-file scan, 2026-12-21)

3,489,711 lines, no header row, exactly 6 comma-separated fields on every line:

```
22_B,2017-01-07 01:16:37.015000,50.15,207.7,1483780597015,D4:F5:13:F9:BE:01
```

- `id`: 14 sensor ids `21_A … 34_B` (pattern `^[0-9]+_[AB]$`), plus two odd
  ids `65A0_FC39` (116,738 rows) and `0CA8_F839` (38,196 rows).
- `datetime`: the epoch timestamp rendered in US Pacific local time. It is
  exactly `timestamp − 8 h` on every clean row, or `− 7 h` for the 28 rows after
  the 2017-03-12 PDT switch, which makes it a consistency check.
- `frequency (hz)`: grid frequency, not emitted (already covered in the corpus).
- `voltage (volt)`: printed with **four significant digits**: `207.7`
  (>= 100 V), `91.28` (10–99.99 V), `0.000` (0 V). The screening note
  assumed one decimal, which is wrong for sub-100 V rows.
- `timestamp`: integer epoch milliseconds, the sort key.
- `MACaddress`: device MAC, uppercase. No clean row has a blank MAC. MACs are
  used only for grouping and never emitted.

What the full scan found, and how each finding is handled:

1. **Transmission-corrupted 26_A block.** 1,901 lines (0.054%) are malformed.
   Their faults include bit-flipped characters in any field, `<null>` tokens,
   control-character prefixes on the id, shifted fields and stray quote
   characters, and one line containing a fragment of another record. All of
   them are 26_A rows in four bursts between 2016-12-10 22:57 and 2016-12-12
   01:04 UTC. Inside these bursts, corruption also yields well-formed but
   wrong values: `994.0` V among ~194 V readings, and MACs bit-flipped to other
   valid hex MACs. Policy: a **pinned quarantine window** for 26_A,
   2016-12-10 22:47 – 2016-12-12 01:14 UTC (the bursts padded by 10 min).
   All malformed rows are dropped. Build and verify **fail** if any malformed
   row cannot be placed inside that window, using its timestamp field, any
   in-range 13-digit epoch in a shifted field, or its datetime + 8 h. They also
   fail if its id field, with non-alphanumeric characters removed, is not
   `26_A`. Every well-formed 26_A row inside the window is dropped too:
   19,271 rows, or about 9.6k after the duplicate copy is removed. Outside
   the window, not one line fails any field check.
2. **Duplicated blocks.** The file repeats large runs verbatim. For example,
   the whole 26_A run of 102,674 lines appears twice. Exact duplicate
   (timestamp, voltage) rows are dropped: 222,080 rows in total. No
   same-timestamp rows with different voltages occur.
3. **Devices move between ids.** Several MACs appear under more than one id,
   always in disjoint time ranges with no shared timestamps:
   - the short installation or test sessions on 2016-12-09/10 and 2017-03-11/12;
   - device `…BE:01`, which is 24_A until early January, then 22_B;
   - the two odd ids, which carry the MACs of 26_A (`…BE:78`, Jan 5–25) and
     23_B (`…5C:5B`) at voltage levels close to those ids, so they are
     probably garbled labels of those households.

   Each sample is therefore one **(id, MAC) deployment**. The odd ids are
   **excluded** rather than guessed back to 26_A or 23_B, and listed in
   `filtered/<id>/excluded_ids.tsv`.

4. **No-reading sentinel.** 6,006 rows read exactly `70.35` V with
   frequency `0.000` Hz. These are every row of the installer unit
   (`…57:1D`) and single rows from other units right after power returns,
   followed by ~33 Hz start-up readings. The same value on every device
   means a firmware default, not a measurement, so these rows are dropped
   and counted (`sentinel_rows`). Genuine outages look different: `0.000` V
   with `50.00` Hz, reported at the same instant by several households
   (e.g. 24_A and 25_A at 2017-01-11 01:46:01). Those are kept.

## What is collected

One primary series, `pqmea_household_mains_rms_voltage_decivolt_u16`: the
outlet RMS voltage in integer decivolts, uint16 little-endian.

- **Conversion** (no float math): `mV = int(int_part)*1000 +
  int(frac.ljust(3,'0'))`, `dv = (mV + 50) // 100`. This is exact for every
  reading >= 100 V and for 0 V. Sub-100 V readings with nonzero hundredths
  are rounded half up to 0.1 V (error <= 0.05 V). In the kept samples this
  affects 552 of 3,066,826 values (0.018%), counted per sample as
  `requantized_values`; 480 of them are in 23_B. Decivolts are kept because
  0.1 V is the source resolution of virtually every reading.
- **Sample = one sensor deployment** = all kept rows of one (id, MAC) pair,
  stable-sorted by timestamp. Deployments of an id are numbered `d1, d2, …`
  by first timestamp (`24_A_d1.bin`, `24_A_d2.bin`, …). A number above 1
  means earlier, shorter deployments of that id were dropped.
- A deployment is dropped whole if it has fewer than **10,000** values
  (under about 8 h of logging) or one value holds >= 80% of them. Of the
  37 (id, MAC) groups left after quarantine and sentinel removal, 22 are
  dropped: the installation and test fragments (at most 7,072 values) and
  the short March 2017 re-visits. In addition, 11 sentinel-only groups and
  38 bit-flipped-MAC groups vanish entirely. Every deployment is listed with counts, status and reason in
  `filtered/<id>/deployments.tsv` (no MACs).
- 0 V readings are real outages and are kept (27 zeros across the samples).
  Time gaps are left as they are: no fill, no resampling.

## Realized scope (build of 2026-12-21)

15 samples from 14 households (24_A has two devices), 3,066,826 values,
6,133,652 bytes. Values per sample: min 91,841, median 192,064, max 325,962,
i.e. 184–652 KB each. Each covers 14–76 days. While a sensor logs, rows
arrive irregularly every ~1–6.5 s (median 2.3 s), with multi-hour to
multi-day gaps between logging runs. Range 0–2,589 dV. The lowest nonzero
readings are 18.8–162 V depending on the household, and the typical level
differs by household (medians 163.6–223.6 V).

This is the whole published dataset. It is a small family of 15 samples, not 50+.

## Breadth

`zlsim.py gate` (Strict v2) on the realized build returns **OK**. Own ratio
3.40 (top op `zl.delta_int`). The nearest family is `tr_train:srtm_skadi_elevation`
(fdist 0.218, d_bf 0.214, not a clone), followed by `appl_rh` (0.346) and the CT
slice i16 families (0.39). The downstream UCI household `power_voltage`
family is in the 16-bit library but not among the 10 nearest, the 10th of
which is at fdist 0.426. Neither are the radnet cpm families. There are no
sibling clones, no fill warnings and no interleave warnings.

## Scripts

- `download.sh`: dataset JSON + CSV, pinned and validated (see above).
- `build.sh` → `scripts/pqmea_voltage.py build`: byte-level line parser
  with full row validation, a datetime/timestamp consistency check, the
  pinned quarantine, integer conversion, grouping, sort, dedup and
  exclusion. It writes the samples, the index, `deployments.tsv` and
  `excluded_ids.tsv`.
- `verify.sh` → `scripts/verify_samples.py`: an independent
  re-implementation. It parses text with `str.split`, checks the datetime
  with the `datetime` module and converts voltages with `Decimal` and
  `ROUND_HALF_UP`. It compares every byte, the index fields, the deployment
  table and the exclusion decisions. It also checks the manifest
  `sample_count`/`total_size_bytes`, the floors, constant or byte-identical
  samples, and that no MAC address appears in any output file.
- `pqmea_voltage.py selftest`: synthetic CSV covering duplicates,
  same-timestamp conflicts, the odd id, a PDT row, the sentinel (and a
  70.35 V row with a nonzero frequency, which is kept), quarantine rows
  (well-formed, bit-flipped, shifted fields), and fatal cases: malformed
  outside the window, malformed of another id inside the window,
  datetime/timestamp mismatch, blank or lowercase MAC, 7 fields.
