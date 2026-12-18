#!/usr/bin/env python3
"""
Refresh the flood-level columns of the ESTOFS/STOFS master list from the
NWS NWPS API, so the plotting code (csdlpy + estofs) can stay unchanged.

    python update_masterlist_nwps.py masterlist.csv masterlist_new.csv
    python update_masterlist_nwps.py --github masterlist_new.csv
        (--github reads scripts/masterlist.csv from noaa-ocs-modeling/estofs-1.5.1)

For every row with an NWSID it queries
    https://api.water.noaa.gov/nwps/v1/gauges/<NWSID>
and rewrites:
    Minor/Moderate/Major MLLW ft   flood stage, ft above MLLW
    Minor/Moderate/Major MHHW ft   flood stage, ft above MHHW  (what the plots use)
Conversions use the gauge's own NWPS datum table (stage + offset of that datum).
Other columns (ETSS datums, coordinates, URLs, ...) are copied unchanged.
Placeholder ids (ZZZZZ, TMP..) are skipped.
Rows whose gauge has no flood stages or no MHHW/MLLW datum keep their old values.
A change report is written to <output>.changes.csv.
Needs Python 3 and internet access; no extra packages.
"""
import csv
import io
import json
import re
import sys
import time
from urllib.request import Request, urlopen

NWPS_URL = 'https://api.water.noaa.gov/nwps/v1/gauges/'
GITHUB_URL = ('https://raw.githubusercontent.com/noaa-ocs-modeling/'
              'estofs-1.5.1/master/scripts/masterlist.csv')
NWS_LID = re.compile(r'^[A-Z]{4}[0-9]$')     # e.g. CPTR1
MISSING = -9999.
CATS = [('Minor', 'minor'), ('Moderate', 'moderate'), ('Major', 'major')]


def get_gauge(lid, timeout=30, retries=2):
    url = NWPS_URL + lid.strip().lower()
    for attempt in range(retries + 1):
        try:
            req = Request(url, headers={'Accept': 'application/json',
                                        'User-Agent': 'masterlist-update'})
            with urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode('utf-8'))
        except Exception as e:
            err = e
            time.sleep(1 + attempt)
    print('[warn] %s: %s' % (lid, err))
    return None


def num(x):
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return None if x <= MISSING else x


def flood_levels(gauge):
    """{'Minor': (mllw_ft, mhhw_ft), ...} from an NWPS gauge, or {} if unusable."""
    offsets = {}
    for d in ((gauge.get('datums') or {}).get('vertical') or {}).get('value') or []:
        ab = str(d.get('abbrev', '')).replace('*', '').strip().upper()
        v = num(d.get('value'))
        if ab and v is not None:
            offsets[ab] = v
    if 'MHHW' not in offsets or 'MLLW' not in offsets:
        return {}
    flood = gauge.get('flood') or {}
    if str(flood.get('stageUnits', 'ft')).lower() not in ('ft', 'feet'):
        return {}
    cats = flood.get('categories') or {}
    out = {}
    for col, cat in CATS:
        stage = num((cats.get(cat) or {}).get('stage'))
        if stage is not None:
            out[col] = (round(stage + offsets['MLLW'], 2),
                        round(stage + offsets['MHHW'], 2))
    return out


def fmt(x):
    return ('%.2f' % x).rstrip('0').rstrip('.')


def read_rows(inp):
    if inp.startswith('http'):
        with urlopen(Request(inp, headers={'User-Agent': 'masterlist-update'}),
                     timeout=60) as r:
            text = r.read().decode('utf-8')
    else:
        with open(inp, newline='') as f:
            text = f.read()
    reader = csv.DictReader(io.StringIO(text, newline=''))
    return reader.fieldnames, list(reader)


def main(inp, outp):
    fields, rows = read_rows(inp)

    changes = []
    n_ok = n_skip = 0
    for row in rows:
        lid = (row.get('NWSID') or '').strip().upper()
        if not NWS_LID.match(lid):
            continue
        gauge = get_gauge(lid)
        levels = flood_levels(gauge) if gauge else {}
        if not levels:
            n_skip += 1
            changes.append([lid, row.get('NOSID', ''), 'no NWPS flood levels/datums; kept old', '', ''])
            continue
        n_ok += 1
        for col, (mllw, mhhw) in levels.items():
            for key, new in ((col + ' MLLW ft', mllw), (col + ' MHHW ft', mhhw)):
                if key not in row:
                    continue
                old = row[key]
                new_s = fmt(new)
                try:
                    same = abs(float(old) - new) < 0.005
                except ValueError:
                    same = False
                if not same:
                    changes.append([lid, row.get('NOSID', ''), key, old, new_s])
                    row[key] = new_s
        time.sleep(0.1)          # be gentle with the API

    with open(outp, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)
    rep = outp + '.changes.csv'
    with open(rep, 'w', newline='') as f:
        w = csv.writer(f)
        w.writerow(['NWSID', 'NOSID', 'column', 'old', 'new'])
        w.writerows(changes)
    n_chg = sum(1 for c in changes if c[3] != '' or c[4] != '')
    print('updated %d gauges, skipped %d, %d values changed' % (n_ok, n_skip, n_chg))
    print('wrote %s and %s' % (outp, rep))


if __name__ == '__main__':
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    src = GITHUB_URL if sys.argv[1] == '--github' else sys.argv[1]
    main(src, sys.argv[2])
