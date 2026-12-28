"""Bounded, read-only forum probe for the 2026-12-23 preliminary study.

Not a corpus crawler: fixed discovery strata, no authentication, no game-log
requests, no forum writes. Output includes public post text for local review;
keep that in local AppData (not Git) and publish only references/paraphrases.
Run with the project's .venv Python (selectolax.lexbor).
"""
import argparse
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlsplit, parse_qs
from urllib.request import Request, urlopen

from selectolax.lexbor import LexborHTMLParser

BASE = 'https://www.mafiaonline.ru/forum/'
STRATA = [(48, 1, 30), (49, 1, 30), (50, 1, 20), (49, 3, 5),
          (49, 10, 5), (49, 25, 5), (50, 3, 5)]
TARGETS = [533226, 532396, 533872, 533680, 534272, 519393, 525766,
           533949, 524594, 532891, 523462, 523840, 523456, 524512,
           524376, 521352, 534174]
TARGET_PIDS = [2252336, 1956229, 1951433, 1677953]


def get(url):
    time.sleep(0.65)
    req = Request(url, headers={'User-Agent': 'SnakePit research (read-only preliminary forum review)'})
    with urlopen(req, timeout=20) as res:
        raw = res.read()
        final = res.url
    return LexborHTMLParser(raw), final, hashlib.sha256(raw).hexdigest()


def txt(node):
    return node.text(separator=' ', strip=True) if node else ''


def query(url, key):
    return parse_qs(urlsplit(url).query).get(key, [''])[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--out', required=True, type=Path)
    args = ap.parse_args()
    if args.out.exists():
        raise SystemExit('Refusing to overwrite an existing probe output')
    result = {'retrieved_utc': datetime.now(timezone.utc).isoformat(),
              'strata': [], 'topics': [], 'errors': []}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    def checkpoint():
        temp = args.out.with_suffix('.partial.json')
        temp.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
        temp.replace(args.out)
    discovered = {}
    for fid, page, cap in STRATA:
        url = f'{BASE}viewforum.php?id={fid}&p={page}'
        try:
            tree, final, digest = get(url)
            links = {}
            for a in tree.css('a[href]'):
                href = a.attributes['href']
                if 'viewtopic.php?id=' not in href:
                    continue
                tid = query(href, 'id')
                if tid.isdigit():
                    links.setdefault(tid, txt(a))
            selected = list(links.items())[:cap]
            result['strata'].append({'forum':fid,'page':page,'url':final,'sha256':digest,
                                    'listed':len(links),'selected':selected})
            for tid, title in selected:
                discovered.setdefault(f'id={tid}', []).append(f'forum:{fid}:page:{page}')
        except Exception as e:
            result['errors'].append({'url':url,'error':str(e)})
    for tid in TARGETS:
        discovered.setdefault(f'id={tid}', []).append('targeted:web-search')
    for pid in TARGET_PIDS:
        discovered.setdefault(f'pid={pid}', []).append('targeted:web-search')
    for n, (key, selection) in enumerate(discovered.items(), 1):
        url = BASE + 'viewtopic.php?' + key
        try:
            tree, final, digest = get(url)
            canonical_node = tree.css_first('link[rel=canonical]')
            canonical = urljoin(final, canonical_node.attributes.get('href','')) if canonical_node else final
            data = {'requested':url,'canonical':canonical,'selection':selection,
                    'title':txt(tree.css_first('title')), 'pages':[], 'posts':[]}
            visited = set()
            for _ in range(3):
                if final in visited:
                    break
                visited.add(final)
                data['pages'].append({'url':final,'sha256':digest})
                for post in tree.css('.posts-thread .post'):
                    msg = post.css_first('.postmsg')
                    pid = post.attributes.get('id','').removeprefix('p')
                    if not msg or not pid.isdigit():
                        continue
                    hrefs = [urljoin(final, a.attributes['href']) for a in msg.css('a[href]')]
                    games = sorted({m for h in hrefs for m in re.findall(r'/log/(\d+)', h)})
                    badges = [a.attributes.get('title','') for a in post.css('dl img[title]') if 'moder/' in a.attributes.get('src','')]
                    data['posts'].append({'pid':pid,'url':f'{BASE}viewtopic.php?pid={pid}#p{pid}',
                        'author':txt(post.css_first('dt strong a')),
                        'display_role':txt(post.css_first('.usertitle')),'badges':badges,
                        'date':txt(post.css_first('.col-md-10 .clearfix .pull-left')),
                        'games_linked':games,'links':hrefs,'text':msg.text(separator='\n',strip=True)})
                next_node = tree.css_first('link[rel=next]')
                if not next_node:
                    data['more_pages'] = False
                    break
                data['more_pages'] = True
                nxt = urljoin(final, next_node.attributes['href'])
                if urlsplit(nxt).hostname != 'www.mafiaonline.ru':
                    break
                # Only continue on the same thread.
                if '/forum/viewtopic.php' not in nxt or query(nxt,'id') != query(canonical,'id'):
                    break
                tree, final, digest = get(nxt)
            result['topics'].append(data)
            print(f'{n}/{len(discovered)} {key}: {len(data["posts"])} posts',flush=True)
        except Exception as e:
            result['errors'].append({'url':url,'error':str(e)})
            print(f'{n}/{len(discovered)} {key}: {e}',flush=True)
        checkpoint()
    result['complete'] = True
    checkpoint()


if __name__ == '__main__':
    main()
