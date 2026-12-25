# RouteViews route-views.eqix announced IPv4 prefix address uint32 development

## Outcome

Accepted `routeviews_eqix_bgp4mp_update_announced_ipv4_prefix_addr_u32`. It holds the network address of every IPv4 prefix announced in the classic NLRI field of BGP UPDATE messages logged by the University of Oregon RouteViews **route-views.eqix** collector (Equinix Ashburn IXP). Values are uint32 in MRT record order, then NLRI order, with one sample per 15-minute MRT UPDATES file.

This is the sixth recipe from the RouteViews archive, and it differs from the other five in both collector and quantity:

| Recipe | Collector | Quantity |
|---|---|---|
| `routeviews_rv2_rib_bgp_as_path_length_u8` | route-views2 | AS-path length |
| `routeviews_rv6_rib_ipv6_prefix_length_u8` | route-views6 | IPv6 prefix length |
| `routeviews_linx_rib_route_originated_time_u32` | route-views.linx | route originated time |
| `routeviews_amsix_bgp_update_arrival_time_us_u64` | route-views.amsix | message receive time |
| `routeviews_sydney_bgp4mp_update_community_value_u32` | route-views.sydney | community words |

No source file is shared with them. The new quantity is a position in the IPv4 address space. No local or downstream family stores IP addresses.

## Source and rights

- **Source:** `https://archive.routeviews.org/route-views.eqix/bgpdata/YYYY.MM/UPDATES/updates.YYYYMMDD.0000.bz2`.
- **Slots:** the 00:00 UTC file on the 1st and 15th of every month, 2020-01 to 2026-12. That is 168 slots, of which 162 are collected.
- **Skipped slots (6):** 20260201 returns HTTP 404. 20220301, 20241201, 20241215, 20250101 and 20250115 are 14-byte empty bzip2 files. All six are declared in `[schedule]` and never substituted.
- **Download:** 478,421,605 bytes. Every file is pinned by URL, Content-Length, ETag and sha256 (162/162).
- **License:** CC BY 4.0. www.routeviews.org/routeviews/ and /routeviews/licenses/ state: "Use of the data created and owned by RouteViews ("RouteViews Data") is licensed under a Creative Commons Attribution 4.0 International License (CC BY 4.0)".
  - Cite DOI 10.7264/1y7v-2d90.
  - The commercial terms add attribution requirements for sold derivatives: the attribution line, the logo and a boilerplate description.
  - `download.sh` re-checks the grant sentence and the attribution line on every run.
- **Safety:** the values are public routed block addresses. 99.98% are /24 or shorter. The 0.012% /32 entries are globally propagated host routes. No personal data.

## Shape and conversion

**Decode path:**
1. Stream-decompress the bz2 and walk the MRT records: types 16 and 17, skipping the 4-byte microsecond field of type 17.
2. Walk subtypes 1 and 4. Subtypes 6–11 are fatal.
3. Use the AFI to set the peer and local IP widths.
4. Check the BGP marker, and that the BGP length equals the MRT bytes left.
5. Walk UPDATE messages only. Skip the withdrawn routes and the whole path-attribute block, including MP_REACH and MP_UNREACH.
6. For each classic NLRI entry: length L ≤ 32, then ceil(L/8) octets, right-padded to 4, unpacked `>I` and stored as LE uint32.

No masking, sorting, deduplication or remapping is applied. The prefix length, withdrawn prefixes and IPv6 prefixes are not emitted.

**ADD-PATH peer:** in `updates.20220115.0000`, peer AS57695 (206.126.236.214) sends ADD-PATH-encoded NLRI under plain subtype 4.
- 18,468 of its 19,933 NLRI blocks are invalid as classic NLRI.
- The encoding is decided per file and per peer, and the path IDs are dropped.
- A peer that mixes encodings is fatal.
- This is the only such peer in the build: 69,187 prefixes.

**Natural record:** one published 15-minute UPDATES file, the same boundary as the accepted amsix and sydney UPDATES recipes. The 2022-02-15 file (3.64 M values, table transfers after peer session resets) is kept whole.

## Accepted output

- **Totals:** 162 samples, 38,354,452 values, 153,417,808 bytes.
- **Per sample:** 56,876 to 3,641,383 values, median 192,317.5 (p10 105,845, p90 367,982). Distinct values per sample range from 2,691 to 639,421.
- **Global range:** 16,777,216 (1.0.0.0) to 3,758,095,872 (223.255.255.0). No value falls in 0/8, 10/8, 127/8 or 224+/8.
- **Prefix-length mix:**
  - /24 63.1%, /22 11.5%, /23 10.6%, /20 4.9%, /21 4.7%, /19 2.1%.
  - Longer than /24: 0.022% (/32: 4,485 values). No /0.
- **Alignment:** 99.73–100% of values per file have a zero low byte. No prefix has host bits set past L.
- **Locality:** consecutive values share a /16 5.7–2,441× more often than an exact shuffle of the same values would (median 68×).
- **Repeats:** the largest modal share is 13.2% (20200601). The 80% fill threshold is never reached.
- **Records:** every record in every file is MRT type 17 subtype 4. There are 14–30 NLRI peers per file.
- **Strict v2:** OK. The nearest family is `tr_train:air_dewp` (fdist 0.2357, d_bf 0.395, c_top3 0.64). best_bf 3.82, top op `zl.field_lz`, gap_pct -8.48. No redundant, sibling, fill or interleave flags.

## Judge checks

- **Gate:** `gate.py` PASS, no warnings.
- **verify.sh:** I ran it myself; exit 0 and 162/162 samples byte-identical.
  - It re-derives every sample with the second decoder.
  - It checks every download's sha256 against the pins.
  - It checks every index statistic and counter against the stored bytes.
- **build.sh:** reads only local downloads. `rv_nlri.py` makes no network calls. The driver's build log shows the self-test OK and totals matching the index.
- **Third decoder:** I wrote my own minimal MRT/BGP decoder in /tmp. It reproduces `updates_20220115`, `updates_20200601` and `updates_20250415` byte for byte.
  - For AS57695 it confirms that the path IDs are small integers (2, 3, 1, 4, 7 most common).
  - The 69,187 prefixes decoded for that peer are all /24-aligned and none is a bogon.
- **Byte inspection:** I read six samples with `struct`.
  - The values are realistic prefixes: runs of neighbouring /24s, RIPE RIS beacons 84.205.64–79.0, re-announcement bursts.
  - No 0.0.0.0 anywhere.
  - Overlap of distinct values between files is 0.4–5% (Jaccard), so the samples are not near-duplicates.
  - The index aggregates match the builder's claims.
- **Skipped slots:** I sent a HEAD request to three of them. 20241201 and 20220301 are 200 with 14 bytes; 20260201 is 404.
- **License:** I fetched both RouteViews pages and read the full commercial-terms text. Beyond CC BY attribution it only adds attribution requirements for sold derivatives.
- **Novelty:**
  - `novelty.py --type/--instrument/--archive` and `--terms`: 0 matches.
  - `novelty.py --url` with the full URL crashes on a malformed URL in another recipe (a tool bug, not this recipe's). I grepped manually instead: route-views.eqix appears only in this recipe and its ledger row.
  - Downstream `transformer/source_data/le-u32` has no IP-address family.
- **Genuine quantity, not an opaque ID:** the values carry magnitude and ordering meaning: alignment, the IANA /8 allocation structure, and address-space locality. Precedent exists in the accepted address-space families: memory data addresses u64, block I/O offsets u64, and detector pixel/event addresses u32.
- **Width honesty:** IPv4 addresses are natively 32-bit and the upper bytes are fully used. The zero low byte comes from prefix alignment, not from widening.
- **Hygiene:** no credentials in any script. `scripts/__pycache__` is covered by `.gitignore`.
