# etalab_geodvf_residential_built_surface_m2_u16

Declared built floor area (`surface_reelle_bati`, integer m²) of every
residential local (`type_local` = `Appartement` or `Maison`) in French
real-estate transactions. The source is Etalab's geo-DVF, a normalised version
of the DGFiP *Demandes de valeurs foncières* (notarial deed declarations).
The output is one little-endian `uint16` sample per published
département × calendar-year file.

- **Source**: `https://files.data.gouv.fr/geo-dvf/2025-12/csv/<YEAR>/departements/<DEP>.csv.gz`
  in the dated delivery 2025-12 (DGFiP April 2026 release, data through
  2025-12-31), years 2021–2025, 97 départements per year, 485 files,
  537,765,716 bytes. The rolling `latest/` folder is never used.
- **Licence**: Licence Ouverte / Open Licence v2.0 (`lov2` in the data.gouv.fr
  API record, which `download.sh` checks).
- **Privacy**: only the floor-area column is emitted. No prices, addresses,
  parcel or mutation ids, dates or coordinates are written, following the
  DGFiP condition that reuse must not allow re-identification (LPF art. R112 A-3).

## Files

| file | role |
|---|---|
| `discover.sh` | Documents how `sources.tsv` was resolved: per-year HTML directory listing (département set and sizes) plus the anonymous S3 ListObjects (MD5 ETags). Run once, on 2026-12-22. |
| `sources.tsv` | 485 pinned rows: `year, departement, url, size_bytes, md5`. |
| `download.sh` | Checks the API licence, re-fetches the 5 listings (they must match `sources.tsv`), then fetches each file with `curl -fL -C -` and validates its size, MD5, header and département. |
| `build.sh` → `scripts/geodvf.py build` | Writes one `uint16` sample per file, plus the index and `filtered/<id>/build_summary.json`. |
| `verify.sh` → `scripts/verify_geodvf.py` | Independent re-derivation (`csv.reader` path), byte comparison, index and manifest checks. |

## Policy

- Keep only rows with `type_local` ∈ {Appartement, Maison}, cross-checked
  against `code_type_local` (1/2). Dépendances and commercial premises are
  excluded.
- An empty surface counts as missing: the row is dropped and counted. Such
  rows are rare, and more than 1% in a year is fatal.
- A surface must be a plain digit string with `0 < v <= 65535`. A decimal,
  a zero or an overflow is **fatal**. Values are never clamped.
- Native row order is kept. That includes the repeats of one local across
  the parcels and dispositions of a mutation. There is no dedup, no sorting,
  and no concatenation across files.
- Houses and apartments stay in one series: same field, unit and process.

## Caveats

- Since the October 2026 delivery, data.gouv.fr lists the per-geography tree
  as "[ARCHIVE] … suppression au 31/11/2026". On 2026-12-22 the dated
  `2025-12/` tree was still served in full. If it is removed, `download.sh`
  fails loudly. The recipe would then need re-pinning to the national annual
  files of a later delivery, which have the same schema and rows sorted by
  département.
- 2025 is the newest year of the delivery. It covers January–December 2025,
  but deeds registered late may be missing.
- Values above 255 m² are about 0.5–3% of each file, so the upper byte is
  mostly zero. The width is still honest: probe maxima reach 3,160 m².
