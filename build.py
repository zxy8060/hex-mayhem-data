#!/usr/bin/env python3
"""Build the offline Path B snapshot. Standard library only; never used by the desktop.

Input: a verified aramhex snapshot (normal/ and optional normal/bands/high/),
plus cached OP.GG HTML pages. Publishing occurs only after all quality gates pass.
"""
from __future__ import annotations
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time
from functools import lru_cache
from datetime import datetime, timezone
from urllib.request import Request, urlopen

CN_BASE = 'https://raw.githubusercontent.com/czgreat/aramhex-data/main'
FILES = ('heroes.json', 'augments.json', 'hero_augments.json', 'core_builds.json',
         'item_metadata.json', 'hero_item_holdings.json', 'hero_items.json',
         'equipment_heroes.json', 'equipment_recommendation_heroes.json',
         'hero_augment_items.json', 'meta.json')
LIMIT = 25 * 1024 * 1024


@lru_cache(maxsize=40)
def read_existing(path):
    return json.loads(path.read_text(encoding='utf-8'))


def read(path, default=None):
    return read_existing(path) if path.exists() else default


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False), encoding='utf-8')


def fetch(url):
    # Sequential, bounded, and no retry on denial/rate limiting (HTTPError aborts the run).
    time.sleep(0.7)
    request = Request(url, headers={'User-Agent': 'hex-mayhem-assist-data/1.1 (offline snapshot builder)'})
    with urlopen(request, timeout=30) as response:
        body = response.read(LIMIT + 1)
    if len(body) > LIMIT:
        raise ValueError(f'response too large: {url}')
    return body


def refresh_cn(target):
    latest_bytes = fetch(f'{CN_BASE}/latest.json')
    manifest = json.loads(latest_bytes)
    relative = manifest['path']
    if not re.fullmatch(r'[A-Za-z0-9_./-]+', relative) or '..' in relative:
        raise ValueError('invalid upstream snapshot path')
    for name, checksum in manifest['files'].items():
        if name not in FILES and not (name.startswith('bands/high/') and name.rsplit('/', 1)[-1] in FILES):
            continue
        if '..' in name:
            raise ValueError('invalid upstream filename')
        dest = target / 'normal' / name
        old = dest.read_bytes() if dest.exists() else b''
        body = old if hashlib.sha256(old).hexdigest() == checksum['sha256'] else fetch(f'{CN_BASE}/{relative}/{name}')
        if hashlib.sha256(body).hexdigest() != checksum['sha256']:
            raise ValueError(f'checksum mismatch: {name}')
        json.loads(body)
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(body)
    for name in FILES:
        if name not in manifest['files']:
            raise ValueError(f'missing CN source table: {name}')
    (target / 'latest.json').write_bytes(latest_bytes)


def rate(value):
    value = float(value)
    if not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f'invalid rate: {value}')
    return value


def normalize_id(value, items):
    value = str(value)
    if value in items:
        return value
    base = str(int(value) % 10000)
    matches = [i for i in items if str(int(i) % 10000) == base]
    if base in matches:
        return base
    if len(matches) == 1:
        return matches[0]
    raise ValueError(f'unknown item ID: {value}')


def item_rows(raw):
    # Published CN tables use hero -> item-keyed map; the list form is accepted
    # for fixtures/explicit exports, with an ID required on each record.
    if isinstance(raw, list):
        return [(str(row['item_id']), row) for row in raw]
    return list(raw.items())


def item_evidence(raw, denominator, items):
    output = {}
    for item_id, row in item_rows(raw):
        normalized = normalize_id(item_id, items)
        games, wins = int(row['games']), int(row['wins'])
        if games <= 0 or not 0 <= wins <= games:
            raise ValueError('invalid holding games/wins')
        pick = row.get('pick_rate', row.get('pick'))
        if pick is None:
            if denominator <= 0:
                raise ValueError('holding denominator unavailable')
            pick = games / denominator
        output[normalized] = {'games': games, 'wins': wins, 'win_rate': rate(wins / games), 'pick_rate': rate(pick)}
    return output


def classify(ids, items):
    tags = [t for i in ids for t in items[i].get('types', [])]
    ad = tags.count('Damage')
    ap = tags.count('SpellDamage')
    if ap > ad and ap >= max(1, len(ids) / 2):
        return 'ap', '法术爆发'
    if ad > ap and ad >= max(1, len(ids) / 2):
        if tags.count('CriticalStrike') >= 2:
            return 'ad', '暴击输出'
        if tags.count('ArmorPenetration') >= 2:
            return 'ad', '穿甲输出'
        return 'ad', '战士 / 持续输出'
    if tags.count('Health') + tags.count('Armor') + tags.count('SpellBlock') >= 3:
        return 'tank', '坦克前排'
    return 'mixed', '混合输出'


def decode_opgg(page, patch):
    """Decode actual RSC section props. Rates on this page are percentages.

    Chunks can split a JSON record anywhere, so concatenate before decoding.
    Context comes from the section heading and the active query, not arbitrary
    numbers in translations, menus, metadata, or another game mode.
    """
    chunks = []
    for match in re.finditer(r'self\.__next_f\.push\(\[1,("(?:\\.|[^"\\])*")\]\)', page):
        chunks.append(json.loads(match[1]))
    records = []
    for line in ''.join(chunks).splitlines():
        try:
            records.append(json.loads(line.split(':', 1)[1]))
        except (ValueError, IndexError):
            continue
    def walk(obj):
        yield obj
        children = obj.values() if isinstance(obj, dict) else obj if isinstance(obj, list) else []
        for child in children:
            yield from walk(child)

    nodes = [node for rec in records for node in walk(rec)]
    queries = [n['query'] for n in nodes if isinstance(n, dict) and n.get('isAramMayhem') is True and 'query' in n]
    if not queries or any(q.get('patch') != patch or q.get('region') != 'global' or q.get('tier') != 'all' for q in queries):
        raise ValueError('OP.GG patch/mode/cohort missing or mismatched')
    labels = {'Core builds': 'routes', 'Starter items': 'starters', 'Boots': 'boots', 'Items': 'items'}
    result = {name: [] for name in labels.values()}
    for node in nodes:
        if not (isinstance(node, list) and len(node) == 4 and node[:2] == ['$', 'section']):
            continue
        descendants = list(walk(node[3]))
        headings = {n['children'] for n in descendants if isinstance(n, dict) and isinstance(n.get('children'), str) and n['children'] in labels}
        if len(headings) != 1:
            continue
        kind = labels[headings.pop()]
        for props in descendants:
            if not isinstance(props, dict) or not isinstance(props.get('data'), list):
                continue
            rows = props['data']
            if not rows:
                continue
            if not all(isinstance(r, dict) and {'ids', 'play', 'win_rate', 'pick_rate'} <= r.keys() for r in rows):
                raise ValueError(f'OP.GG {kind} schema changed')
            normalized = []
            for r in rows:
                games = int(r['play'])
                wr = rate(float(r['win_rate']) / 100)
                wins = round(wr * games)
                if games <= 0 or abs(wins - wr * games) > .01:
                    raise ValueError('OP.GG invalid games/wins')
                normalized.append({'ids': r['ids'], 'play': games, 'wins': wins,
                                   'win_rate': wr, 'pick_rate': rate(float(r['pick_rate']) / 100)})
            if result[kind] and result[kind] != normalized:
                raise ValueError(f'ambiguous OP.GG {kind} cohorts')
            result[kind] = normalized
    if not result['routes'] or not result['starters']:
        raise ValueError('OP.GG schema changed: missing routes or starters')
    return result


def make_route(row, idx, source, kind, items, baseline, holdings):
    ids = [normalize_id(i, items) for i in row['items' if source == 'cn' else 'ids']]
    if kind == 'routes':
        ids = [i for i in ids if items[i].get('category') == 'legendary' or
               (items[i].get('total', 0) >= 2200 and 'Boots' not in items[i].get('types', []))]
        if len(ids) < 2:
            return None
        ids = ids[:3]
    games = int(row['games' if source == 'cn' else 'play'])
    if games <= 0:
        raise ValueError('route without sample count')
    wr = rate(row['win' if source == 'cn' else 'win_rate'])
    pick = rate(row['pick' if source == 'cn' else 'pick_rate'])
    prior = baseline
    if source == 'opgg' and kind == 'routes':
        evidence = [holdings[i] for i in ids if i in holdings]
        if evidence:
            # Per-item priors overlap and must not be reported as route games.
            prior = sum(s['games'] * ((s['wins'] + 500 * baseline) / (s['games'] + 500)) for s in evidence) / sum(s['games'] for s in evidence)
    k = 300 if source == 'cn' else 250
    estimate = (games * wr + k * prior) / (games + k)
    direction, label = classify(ids, items)
    return {'id': f'{source}-{kind}-{idx}', 'items': ids, 'archetype': label, 'direction': direction,
            'source': source, 'games': games, 'win_rate': wr, 'estimate': estimate,
            'wins': int(row.get('wins', round(games * wr))),
            'pick_rate': pick, 'ordered': bool(row.get('ordered', source == 'opgg'))}


def build_band(directory, hero_id, items, foreign=None):
    heroes = read(directory / 'heroes.json', {})
    if hero_id not in heroes or not (directory / 'core_builds.json').exists():
        return None
    baseline = rate(heroes[hero_id]['win_rate'])
    equipment = read(directory / 'equipment_heroes.json', {}).get(hero_id, {})
    denominator = int(equipment.get('games', 0))
    raw_holdings = read(directory / 'hero_item_holdings.json', {}).get(hero_id, {})
    holdings = item_evidence(raw_holdings, denominator, items)
    # This cleaned finished-item cohort excludes interfering augments. Keep it
    # separate from all-player holdings, including its different denominator.
    recommendation_denominator = read(directory / 'equipment_recommendation_heroes.json', {}).get(hero_id, {}).get('games', 0)
    recommendations = item_evidence(read(directory / 'hero_items.json', {}).get(hero_id, {}), recommendation_denominator, items)
    out = {'baseline': baseline, 'equip_games': denominator, 'item_stats': holdings,
           'recommendation_stats': recommendations, 'recommendation_games': recommendation_denominator,
           'routes': [], 'starters': [], 'boots': [], 'foreign_items': [], 'augment_items': {}}
    for idx, row in enumerate(read(directory / 'core_builds.json', {}).get(hero_id, [])):
        route = make_route(row, idx, 'cn', 'routes', items, baseline, holdings)
        if route:
            out['routes'].append(route)
    if foreign:
        for kind in ('routes', 'starters', 'boots', 'items'):
            seen = set()
            for idx, row in enumerate(foreign.get(kind, [])):
                route = make_route(row, idx, 'opgg', kind, items, baseline, holdings)
                if route and tuple(route['items']) not in seen:
                    seen.add(tuple(route['items']))
                    out['foreign_items' if kind == 'items' else kind].append(route)
    augments = read(directory / 'hero_augment_items.json', {}).get(hero_id, {})
    for aid, cohort in augments.items():
        # Destiny first-item record; denominator is the augment/style cohort,
        # not the hero equipment cohort and never a starter-combo rate.
        out['augment_items'][aid] = {}
        for row in cohort['items']:
            iid = row['item']
            denom = int(row.get('style_holders', cohort['total']))
            out['augment_items'][aid].update(item_evidence({iid: row}, denom, items))
    return out


def build(args):
    source = args.source.resolve()
    if args.refresh:
        refresh_cn(source)
    manifest = read(source / 'latest.json')
    patch = manifest['patch']
    items = read(source / 'normal/item_metadata.json')
    aliases = read(args.champions)
    heroes = read(source / 'normal/heroes.json')
    snapshot = {'schema_version': 1, 'patch': patch, 'generated_at': datetime.now(timezone.utc).isoformat(),
                'sources': ['https://github.com/czgreat/aramhex-data'], 'heroes': {}}
    foreign_count = 0
    for hero_id in sorted(heroes, key=int):
        page_path = args.opgg_cache / f'{hero_id}.html'
        if args.opgg and not (args.reuse_opgg and page_path.exists()):
            slug = aliases[hero_id].lower()
            page_path.parent.mkdir(parents=True, exist_ok=True)
            body = fetch(f'https://op.gg/lol/modes/aram-mayhem/{slug}/items')
            decode_opgg(body.decode('utf-8'), patch)
            page_path.write_bytes(body)
        foreign = decode_opgg(page_path.read_text(encoding='utf-8'), patch) if page_path.exists() else None
        foreign_count += bool(foreign)
        normal = build_band(source / 'normal', hero_id, items, foreign)
        high = build_band(source / 'normal/bands/high', hero_id, items)
        snapshot['heroes'][hero_id] = {'normal': normal, 'high': high}
        if len(snapshot['heroes']) % 10 == 0:
            print(f'{len(snapshot["heroes"])}/{len(heroes)} champions validated', flush=True)
    if foreign_count:
        snapshot['sources'].append('https://op.gg/lol/modes/aram-mayhem')
    covered = sum(bool(h['normal']['routes']) for h in snapshot['heroes'].values())
    if covered / len(heroes) < .95:
        raise ValueError(f'route coverage {covered}/{len(heroes)} below 95%')
    if args.require_full:
        item_covered = sum(len(h['normal']['item_stats']) >= 50 for h in snapshot['heroes'].values())
        if min(foreign_count, item_covered) / len(heroes) < .95:
            raise ValueError('full release needs >=95% CN holdings and OP.GG coverage')
    # The complete generation is immutable. A manifest switch occurs last. Readers
    # reject interrupted hash/content pairs and retain their previous valid bundle.
    args.output.mkdir(parents=True, exist_ok=True)
    staging = args.output / 'hero_build_roadmaps.json.tmp'
    write(staging, snapshot)
    digest = hashlib.sha256(staging.read_bytes()).hexdigest()
    immutable = args.output / f'{digest}.json'
    immutable.write_bytes(staging.read_bytes())
    os.replace(staging, args.output / 'hero_build_roadmaps.json')
    write(args.output / 'manifest.json.tmp', {'schema_version': 1, 'patch': patch, 'sha256': digest, 'file': f'{digest}.json',
          'coverage': {'heroes': len(heroes), 'routes': covered, 'foreign': foreign_count}})
    os.replace(args.output / 'manifest.json.tmp', args.output / 'manifest.json')
    print(json.dumps({'patch': patch, 'heroes': len(heroes), 'routes': covered, 'foreign': foreign_count, 'sha256': digest}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, default=Path('src-tauri/resources/aramhex-snapshot'))
    parser.add_argument('--output', type=Path, default=Path('src-tauri/resources/roadmaps'))
    parser.add_argument('--champions', type=Path, default=Path('src-tauri/resources/champion-icons.json'))
    parser.add_argument('--opgg-cache', type=Path, default=Path('.roadmap-cache/opgg'))
    parser.add_argument('--refresh', action='store_true')
    parser.add_argument('--opgg', action='store_true')
    parser.add_argument('--reuse-opgg', action='store_true', help='Resume this collection using already validated same-patch cached pages')
    parser.add_argument('--require-full', action='store_true')
    build(parser.parse_args())
