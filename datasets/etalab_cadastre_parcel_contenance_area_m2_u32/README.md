# etalab_cadastre_parcel_contenance_area_m2_u32

Registered cadastral area (*contenance*, whole m²) of every land parcel in 48
metropolitan French départements, from the Etalab cadastre (data.gouv.fr,
derived from the DGFiP Plan Cadastral Informatisé), vintage **2026-09-01**.
One little-endian `uint32` sample per département, values in the native
published `parcelles.dbf` record order. That order is **not** spatially sorted:
it interleaves the département's communes (consecutive records belong to
different communes 47–88 % of the time; 0.471 in dept 92 to 0.885 in dept 38).
Within one commune each (préfixe, section) is a single contiguous run, but
sections are not always sorted and numéros inside a section are unsorted, so
consecutive values are generally not spatially adjacent parcels. The order is
kept exactly as published.

## Source and license

- Portal: <https://cadastre.data.gouv.fr/datasets/cadastre-etalab>
  (`/data/etalab-cadastre/<vintage>/shp/departements/<dep>/cadastre-<dep>-parcelles-shp.zip`,
  302-redirected to `cadastre.s3.rbx.io.cloud.ovh.net`; vintages since 2017 are retained).
- License: data.gouv.fr API record `https://www.data.gouv.fr/api/1/datasets/cadastre/`
  (id `59b0020ec751df07d5f13bcf`) has `"license": "fr-lo"` = Licence Ouverte /
  Open Licence (Etalab). The upstream DGFiP PCI is `lov2` (Licence Ouverte 2.0).
  Reuse, including commercial reuse, is allowed with attribution. `download.sh` re-checks the licence on every run.
- No personal data: the parcel layer has identifiers, geometry, contenance and
  dates, with no owner information. Only contenance is emitted.

## Selection (deterministic)

The 96 metropolitan codes (01–95 without 20, plus 2A/2B; DOM 971–976 excluded
because Guyane is a different land-tenure regime reaching 9.9e8 m²) are sorted
as strings and every second code is taken from index 0:

`01 03 05 07 09 11 13 15 17 19 22 24 26 28 2A 30 32 34 36 38 40 42 44 46 48 50 52 54 56 58 60 62 64 66 68 70 72 74 76 78 80 82 84 86 88 90 92 94`

`download.sh` re-derives this from the live vintage listing and fails if the
result differs from `sources.tsv`.

## Download (`download.sh`)

Each zip has `parcelles.dbf` as entry 0 at offset 0 (deflate, general-purpose flag
`0x0808`: data descriptor, so the local header carries zero sizes). For each
département:

1. Suffix range GET of the last 8 KB. The zip size (Content-Range total) and the central
   directory entry (CRC32, csize, usize, method 8, offset 0) must match
   `sources.tsv`, or the script fails cleanly.
2. Range GET of bytes `0 .. 30+13+csize-1` (local header + DEFLATE data
   only). This uses a manual resume loop because `curl -C -` cannot be combined with `--range`: each
   attempt asks for the remaining sub-range, the 206 Content-Range is
   validated, and the bytes are appended. Stalls are bounded by
   `--speed-limit 1024 --speed-time 120`, with no `--max-time`.
3. Inflate in memory. Check that the stream ends exactly at the member end, that CRC32 and usize match, that the
   dBASE header satisfies `hlen + nrec*rlen + 1 == usize`, that `contenance` is N 12.0, and that the file ends with a
   `0x1A` terminator.

Total fetched: 546,264,845 bytes, out of 10.2 GB of full zips. Inflated DBFs
(2.63 GB) are never written to disk.

## Build / verify

- `build.sh` streams each member, parses the field descriptors (no hard-coded
  offsets; it currently finds hlen 289, rlen 57 and contenance at bytes 29..41), skips
  records flagged as deleted (`*`), and drops blank values (empty or `.`) as nulls. Zeros are kept.
  Both encodings that occur are parsed: `33446.` left-aligned and NUL-padded, and
  `         9.` right-aligned and space-padded. Any other text is fatal.
- `verify.sh` inflates each member again, locates the field independently,
  and re-parses every value with a regex. It byte-compares the samples and checks that
  kept + nulls + deleted = nrec, along with the index fields (min/max from the stored u32, sha256, counts)
  and the manifest scope. It recomputes the per-département `commune_changes` /
  `commune_change_rate` from an independently located `commune` field. It rejects degenerate series (<1000 values, <100 distinct, a
  dominant value) and fails if no value anywhere exceeds 65,535.

## Scope and character

- 48 samples, 46,078,912 DBF records, 0 deleted records.
- Nulls (blank contenance, dropped and counted): 16,800 of 46,078,912 records
  (0.036 %); per département from 0.0003 % (dept 03, 2 nulls) to 0.17 % (depts 58
  and 11). Realized (build 2026-12-23): 46,062,112 values, 184,248,448 bytes;
  per-département counts are in the index rows and `filtered/<id>/ingest_stats.json`.
- Zeros (kept as real values): 5,590 zero values, present in 43 of 48
  départements (none in 01, 05, 50, 84, 90).
- Maxima: every département has a maximum above 1e6 m². The overall maximum is
  97,060,000 m² (dept 07); the next largest values are 58,744,128 (dept 13),
  28,360,000 (dept 07) and 16,350,000 (dept 74). The maximum needs 27 bits.
- Overall 521,215 values (1.13 %) exceed 65,535 (per département 0.10 % in dept
  92 to 3.6 % in dept 52), so the upper bytes are used sparsely but genuinely;
  u32 follows the N(12,0) source type. About 40–57 % of values are multiples of
  5 (the historical arpentage lattice) and the rest are exact m².
- Record order (measured, not changed): `commune_change_rate` = fraction of
  consecutive DBF records whose `commune` field differs, computed in `build.sh`
  (field located via descriptors, currently record bytes 15..19) and recomputed
  independently in `verify.sh`; range 0.471 (92) – 0.885 (38). A probe on depts
  92, 90 and 52 found every (préfixe, section) as exactly one contiguous run per
  commune, sections in sorted order in only 13/36, 70/101 and 296/426 communes,
  and ~50 % of consecutive within-section numéro pairs decreasing.

## Probe evidence (2026-12-23)

The full dept 90 member was decoded: 137,793 records, 137,724 values, 69 nulls, 0 deleted, max
2,769,575, 978 values > 65,535, and 15,143 distinct values.

## Strict v2 (builder pre-check, 2026-12-23)

Verdict OK. The nearest family is local `stb_puws_rail_waybill_freight_revenue_usd_u32` at fdist 0.195, d_bf 0.039 and c_top3 0.115, so it is not a clone (it fails the fdist and c_top3 criteria). No fill, interleave or sibling warnings. best_bf 2.51 (top op `tokenize_numeric_sorted`), gap -1.58 %.
