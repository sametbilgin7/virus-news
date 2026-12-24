#!/usr/bin/env python3
"""Builds feed.json from ECDC public health events, ECDC flu-season data and CDC NSSP.

Standard library only. Usage:
  build_feed.py --out out/feed.json [--cache DIR] [--max-events 40]
Rules: one request at a time to ECDC (it answers 429 otherwise), an error page is never
treated as data, and a number is published only when a strict pattern matches."""
import argparse, csv, datetime as dt, hashlib, html, io, json, os, re, sys, time, urllib.request
from email.utils import parsedate_to_datetime
from pathlib import Path

HERE = Path(__file__).parent
ECDC = 'https://www.ecdc.europa.eu'
UA = 'Mozilla/5.0 (compatible; outbreak-feed/1.0)'
COUNTRIES = json.loads((HERE / 'countries.json').read_text())
OVERRIDES = json.loads((HERE / 'overrides.json').read_text())

# First match wins, so specific names come before general ones.
DISEASES = [
    ('ebola', r'ebola|bundibugyo'), ('marburg', r'marburg'), ('nipah', r'nipah'), ('mers', r'\bmers|middle east respiratory'),
    ('hantavirus', r'hantavirus'), ('lassa', r'lassa'), ('cchf', r'crimean-congo|cchf'), ('avian-flu', r'avian influenza|a\(h[579]n\d+\)'),
    ('mpox', r'mpox|monkeypox'), ('measles', r'measles'), ('polio', r'polio'), ('cholera', r'cholera'), ('dengue', r'dengue'),
    ('chikungunya', r'chikungunya'), ('zika', r'zika'), ('west-nile', r'west nile'), ('yellow-fever', r'yellow fever'),
    ('malaria', r'malaria'), ('diphtheria', r'diphtheria'), ('hepatitis-a', r'hepatitis a\b'), ('rmsf', r'rocky mountain spotted'),
    ('typhoid', r'typhoid'), ('salmonella', r'salmonell'), ('meningococcal', r'meningococc'), ('botulism', r'botulism'),
    ('shamonda', r'shamonda|orthobunya'), ('covid', r'sars-cov-2|covid'), ('respiratory', r'respiratory virus|winter virus|influenza|\bflu\b|\brsv\b'),
]
SKIP = re.compile(r'variant classification|hiv/aids|surveillance \d{4} - \d{4} data', re.I)

class Unavailable(Exception): pass

def get(url, cache=None, delay=1.5, tries=3):
    path = cache and Path(cache) / (hashlib.sha1(url.encode()).hexdigest() + '.txt')
    if path and path.exists(): return path.read_text()
    for n in range(tries):
        time.sleep(delay * (1 + 3 * n))
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            body = urllib.request.urlopen(req, timeout=40).read().decode('utf-8', 'replace')
        except Exception as e:
            err = e; continue
        if 'Server inaccessibility' in body: err = 'error page'; continue
        if path: path.parent.mkdir(parents=True, exist_ok=True); path.write_text(body)
        return body
    raise Unavailable(f'{url}: {err}')

def text(fragment):
    t = html.unescape(re.sub(r'<[^>]+>', '', re.sub(r'<(/p|/li|br)[^>]*>', '\n', fragment)))
    t = t.replace('\ufeff', '').replace('\u200b', '')
    lines = [re.sub(r'\s+([.,;])', r'\1', re.sub(r'[^\S\n]+', ' ', l)).strip() for l in t.split('\n')]
    return '\n'.join(l for l in lines if l)

def parse_list(page):
    out = []
    for card in re.split(r'data-component-id="zika:card"', page)[1:]:
        m = re.search(r'href="(/en/public-health-events/([^"/]+)/(\d{4}-\d\d-\d\d))"[^>]*>(.*?)</a>', card, re.S)
        if not m: continue
        badges = [text(b) for b in re.findall(r'ui_suite_bootstrap:badge">(.*?)</span>', card, re.S)]
        out.append(dict(id=m[2].lower(), date=m[3], url=ECDC + m[1], title=text(m[4]), badges=badges))
    return out

def parse_detail(page):
    main = page[page.find('id="main-content"'):]
    main = re.sub(r'<(script|style|svg|figure)\b.*?</\1>', '', main, flags=re.S)
    parts = re.split(r'<h2\b[^>]*>(.*?)</h2>', main, flags=re.S)
    sec = {text(parts[i]).lower().split('\n')[0]: text(parts[i + 1]) for i in range(1, len(parts) - 1, 2)}
    drop = re.compile(r'back to threats overview|page contents', re.I)
    clean = lambda k: '\n'.join(l for l in next((v for n, v in sec.items() if n.startswith(k)), '').split('\n') if l and not drop.search(l))
    return clean('key facts'), clean('ecdc assessment')

WORDS = dict(zip('one two three four five six seven eight nine ten eleven twelve'.split(), range(1, 13)))
NUM = r'(\d{1,3}(?:[ \u00a0\u202f,]\d{3})+|\d+|' + '|'.join(WORDS) + ')'
def num(s):
    s = s.lower()
    return WORDS.get(s) or int(re.sub(r'\D', '', s))

CASES = re.compile(r'\b' + NUM + r' (?:laboratory-confirmed |confirmed |probable |locally acquired |human )*(?:[A-Za-z()0-9-]+ ){0,2}?cases\b', re.I)
DEATHS = re.compile(r'including (?:over )?' + NUM + r' (?:related |new )*(?:deaths?|fatalit(?:y|ies))', re.I)
def figures(facts):
    """Only 'N … cases, including M deaths' inside one sentence. Anything looser stays empty."""
    for s in re.split(r'(?<=[a-z)\]])\.\s+', facts):
        d = DEATHS.search(s)
        if not d: continue
        before = list(CASES.finditer(s[:d.start()]))
        if before:
            c, k = num(before[-1][1]), num(d[1])
            if k <= c: return dict(cases=c, deaths=k, quote=s.strip().rstrip('.') + '.')
    return None

def find_countries(s):
    # Headlines glue names on: 'infection-India', 'Ia-Germany'.
    s = re.sub(r'(?<=[a-z])-(?=[A-Z])(?!Bissau|Leste|Kivu|Congo)', ' ', s)
    s2, hits = s, []
    for code, c in sorted(COUNTRIES.items(), key=lambda kv: -max(map(len, kv[1]['match']))):
        for name in sorted(c['match'], key=len, reverse=True):
            rx = re.compile(r'(?<![\w-])' + re.escape(name) + r'(?![\w])')
            m = rx.search(s2)
            if m:
                hits.append((m.start(), code)); s2 = rx.sub(lambda x: '#' * len(x[0]), s2)
    return list(dict.fromkeys(c for _, c in sorted(hits)))

def disease(title):
    return next((k for k, rx in DISEASES if re.search(rx, title, re.I)), None)

def build_events(cache, limit, previous):
    listed = [e for p in range(2) for e in parse_list(get(f'{ECDC}/en/public-health-events?page={p}', cache))]
    if not listed: raise Unavailable('event list is empty: page layout changed?')
    groups, warnings = {}, []
    for e in listed: groups.setdefault(e['id'], []).append(e)
    out = []
    for eid, items in list(groups.items())[:limit]:
        items.sort(key=lambda e: e['date'], reverse=True); e = items[0]
        kind = disease(e['title'])
        if SKIP.search(e['title']): continue
        if not kind: warnings.append(f'{eid}: unknown disease in "{e["title"]}"'); continue
        old = previous.get(eid)
        if old and old['updated'] == e['date'] and old.get('schema') == 1: out.append(old); continue
        try: facts, risk = parse_detail(get(e['url'], cache))
        except Unavailable as x:
            warnings.append(str(x))
            if old: out.append(old)
            continue
        if not facts: warnings.append(f'{eid}: no key facts'); continue
        o = OVERRIDES.get(eid, {})
        # A Europe-wide report is not about the one country its title happens to name.
        titled = [] if re.search(r'EU/EEA|Multi-country', e['title']) else find_countries(e['title'])
        ctry = [c for c in titled or find_countries(facts) if c not in o.get('exclude', [])]
        fig = figures(facts)
        if o.get('noFigures'): fig = None
        if fig:
            # Say whose numbers these are when the sentence covers one country of several.
            named = [c for c in find_countries(fig['quote']) if c in ctry]
            fig['country'] = named[0] if len(named) == 1 and len(ctry) > 1 else None
        out.append(dict(schema=1, id=eid, disease=kind, title=re.sub(r'\s*[–-]\s*(Monthly|Weekly) (update|report|monitoring)$', '', e['title']),
            kind='monitoring' if 'Periodic monitoring' in e['badges'] else 'outbreak',
            active='Active' in e['badges'], updated=e['date'], countries=ctry,
            countryBasis='title' if titled else 'mentioned',
            facts=facts, assessment=risk, figures=fig, url=e['url'],
            history=[dict(date=i['date'], url=i['url']) for i in items]))
    return out, warnings

def rss(page):
    """Items of an RSS or Atom feed as dicts of plain text."""
    out = []
    for item in re.findall(r'<(?:item|entry)[ >].*?</(?:item|entry)>', page, re.S):
        def f(*names):
            for n in names:
                m = re.search(rf'<{n}\b[^>]*>(.*?)</{n}>', item, re.S)
                if m: return text(html.unescape(re.sub(r'<!\[CDATA\[|\]\]>', '', m[1])))
            return ''
        raw = f('pubDate', 'updated')
        try: when = dt.datetime.fromisoformat(raw) if raw[:4].isdigit() else parsedate_to_datetime(raw)
        except (ValueError, TypeError): continue
        link = re.search(r'<link[^>]*href="([^"]+)"', item)
        out.append(dict(title=f('title'), text=f('description', 'summary'), date=when.date().isoformat(), url=link[1] if link else f('link')))
    return out

def build_travel(cache):
    """CDC travel health notices. The level is CDC's own, from the notice title."""
    out = []
    for i in rss(get('https://wwwnc.cdc.gov/travel/rss/notices.xml', cache, 0)):
        m = re.match(r'Level ([1-4]) - (.+)', i['title'])
        kind = m and disease(m[2])
        if not kind:
            print('WARN travel notice skipped:', i['title']); continue
        body, _, listed = re.sub(r'\s*\n\s*', ' ', i['text']).partition('Country List')
        found = find_countries(m[2]) or find_countries(listed)
        out.append(dict(id='cdc-' + i['url'].rstrip('/').split('/')[-1], level=int(m[1]), disease=kind, title=m[2], text=body.strip(), updated=i['date'],
                        countries=[] if len(found) > 100 else found, url=i['url']))  # over 100 countries means everywhere
    if not out: raise Unavailable('no travel notices')
    return out

NEWS = [('ECDC', f'{ECDC}/en/taxonomy/term/1307/feed'), ('ECDC', f'{ECDC}/en/taxonomy/term/1310/feed'), ('CDC', 'https://tools.cdc.gov/api/v2/resources/media/132608.rss'),
        ('UKHSA', 'https://www.gov.uk/search/news-and-communications.atom?organisations%5B%5D=uk-health-security-agency')]
WHO = 'https://www.who.int/api/news/diseaseoutbreaknews?$orderby=PublicationDateAndTime%20desc&$top=30&$select=Title,PublicationDateAndTime,UrlName'
def build_news(cache, previous):
    """Headline, date and link only, and only when the headline is about a disease we know."""
    since, out, warnings = (dt.date.today() - dt.timedelta(days=90)).isoformat(), {}, []
    def add(source, title, date, url):
        kind = disease(title)
        if kind and date >= since and url.startswith('https://') and not re.search(r'\bletter\b', title, re.I):
            out[url] = dict(id=hashlib.sha1(url.encode()).hexdigest()[:12], source=source, title=title, date=date, disease=kind, countries=find_countries(title), url=url)
    def keep(source, x):
        warnings.append(f'news {source}: {x}')
        out.update({n['url']: n for n in previous if n['source'] == source and n['date'] >= since})
    for source, url in NEWS:
        try:
            for i in rss(get(url, cache)): add(source, i['title'], i['date'], i['url'])
        except Exception as x: keep(source, x)
    try:
        for v in json.loads(get(WHO, cache, 0))['value']: add('WHO', v['Title'].strip(), v['PublicationDateAndTime'][:10], 'https://www.who.int/emergencies/disease-outbreak-news/item/' + v['UrlName'])
    except Exception as x: keep('WHO', x)
    return sorted(out.values(), key=lambda n: n['date'], reverse=True)[:60], warnings

def build_season(cache):
    """Influenza-like illness consultation rate per 100 000, all ages, last 60 weeks."""
    raw = get('https://raw.githubusercontent.com/EU-ECDC/Respiratory_viruses_weekly_data/main/data/ILIARIRates.csv', cache, 0)
    names = {n: k for k, c in COUNTRIES.items() for n in c['match']}
    series = {}
    for r in csv.DictReader(io.StringIO(raw)):
        if r['age'] != 'total' or r['indicator'] not in ('ILIconsultationrate', 'ARIconsultationrate') or not r['value']: continue
        code = names.get(r['countryname'])
        if code: series.setdefault((code, r['indicator'][:3]), {}).setdefault(r['yearweek'], []).append(float(r['value']))
    # ECDC sometimes lists a week twice. Rows that disagree by more than 10 % are left out.
    series = {k: {w: v[0] for w, v in s.items() if max(v) - min(v) <= 0.1 * max(v)} for k, s in series.items()}
    out, newest = [], max(w for s in series.values() for w in s)
    for code in sorted({c for c, _ in series}):
        best = max((s for s in ('ILI', 'ARI') if (code, s) in series), key=lambda s: (max(series[code, s]), s == 'ILI'))
        weeks = sorted(series[code, best])[-60:]
        if weeks[-1][:4] < newest[:4]: continue
        out.append(dict(country=code, measure=best, unit='per100k', points=[dict(week=w, value=round(series[code, best][w], 1)) for w in weeks], source='ECDC'))
    return out

def build_us(cache):
    q = "https://data.cdc.gov/resource/vjzj-u7u8.json?$limit=5000&$where=geography='United%20States'%20and%20date%3E'{}'%20and%20pathogen!='ARI'"
    start = (dt.date.today() - dt.timedelta(days=420)).isoformat()
    weeks = {}
    for r in json.loads(get(q.format(start), cache, 0)):
        y, w, _ = dt.date.fromisoformat(r['date'][:10]).isocalendar()
        weeks.setdefault(f'{y}-W{w:02d}', {}).setdefault(r['pathogen'], []).append(float(r['percent_visits']))
    pts = [dict(week=w, value=round(sum(sum(v) / len(v) for v in d.values()), 2)) for w, d in sorted(weeks.items()) if min(len(v) for v in d.values()) == 7]
    return [dict(country='US', measure='ED', unit='percent', points=pts, source='CDC')]

def main():
    a = argparse.ArgumentParser(); a.add_argument('--out', default=str(HERE / 'out/feed.json')); a.add_argument('--cache'); a.add_argument('--max-events', type=int, default=40)
    a = a.parse_args(); out = Path(a.out)
    prev = json.loads(out.read_text()) if out.exists() else {}
    events, warnings = build_events(a.cache, a.max_events, {e['id']: e for e in prev.get('events', [])})
    if len(events) < 0.5 * len(prev.get('events', [])): sys.exit(f'refusing to publish: {len(events)} events, was {len(prev["events"])}')
    season = []
    for f in (build_season, build_us):
        try: season += f(a.cache)
        except Exception as x:
            warnings.append(f'{f.__name__}: {x}')
            src = 'ECDC' if f is build_season else 'CDC'
            season += [s for s in prev.get('season', []) if s['source'] == src]
    try: travel = build_travel(a.cache)
    except Exception as x: warnings.append(f'travel: {x}'); travel = prev.get('travel', [])
    news, w = build_news(a.cache, prev.get('news', [])); warnings += w
    feed = dict(version=1, generated=dt.datetime.now(dt.timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ'),
                events=sorted(events, key=lambda e: e['updated'], reverse=True), travel=travel, news=news, season=season)
    out.parent.mkdir(parents=True, exist_ok=True); tmp = out.with_suffix('.tmp')
    tmp.write_text(json.dumps(feed, ensure_ascii=False, indent=1)); os.replace(tmp, out)
    print(f'{len(events)} events, {len(travel)} travel notices, {len(news)} news, {len(season)} season series, {out.stat().st_size // 1024} KB')
    for w in warnings: print('WARN', w)

if __name__ == '__main__': main()
