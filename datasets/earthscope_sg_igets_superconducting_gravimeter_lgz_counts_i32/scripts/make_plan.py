#!/usr/bin/env python3
"""Regenerate plan.tsv: the 15th of every month inside each kept LGZ epoch.

Pure date arithmetic, no network. The plan was pinned on 2026-12-20:
  MEMB (GWR C021, LGZ epoch 2005-02-15 .. 2024-04-22): 2005-03-15 .. 2024-04-15
  RCHS (GWR iGrav 019, LGZ epoch 2014-12-09 .. open):   2015-01-15 .. 2026-11-15
Months without archived data return HTTP 404 and are recorded as no_data
(probes: MEMB has nothing in 2005, RCHS nothing before 2017-09).
Usage: python3 make_plan.py > ../plan.tsv
"""
import datetime as dt

SPANS = (("MEMB", (2005, 3), (2024, 4)), ("RCHS", (2015, 1), (2026, 11)))


def months(a, b):
    y, m = a
    while (y, m) <= b:
        yield dt.date(y, m, 15)
        m += 1
        if m == 13:
            y, m = y + 1, 1


print("station\tday")
for sta, a, b in SPANS:
    for d in months(a, b):
        print(f"{sta}\t{d.isoformat()}")
