"""Count icon and object words; archived roles/checks are discovery proxies."""
import argparse
import concurrent.futures
from contextlib import closing
import gzip
from hashlib import sha256
import json
import re
import sqlite3
import sys
from collections import Counter, defaultdict
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'source'))
from core.log_parser import LogPageParser
from core.critical_info import ADDRESS
CORPUS=ROOT/'AppData/parser-corpus'
PAT=re.compile(r'\{[^{}]{1,60}\}')
TERMS=re.compile(r'\b(?:пистол\w*|пушк\w*|ствол\w*|оружи\w*|пакет\w*|шляп\w*|капюшон\w*|мешок\w*)\b',re.I)

def one(gid):
    p=CORPUS/'html'/str(gid//1000)/(str(gid)+'.html.gz')
    log=LogPageParser.parse(gzip.decompress(p.read_bytes()))
    police={x.name.casefold() for x in log.picture_players if x.role in {'commissioner','sergeant'}}
    all_icons=Counter();check_icons=Counter();terms=Counter();samples=defaultdict(list);last=None
    for e in log.events:
        if e.kind=='check':last=e.at,e.target.casefold()
        if e.kind!='chat':continue
        icons=PAT.findall(e.text.casefold());all_icons.update(icons)
        recent=last and last[0] is not None and e.at is not None and 0<=e.at-last[0]<=30 and e.actor.casefold() in police and last[1] in {a.casefold() for a in ADDRESS.findall(e.text)}
        if recent:
            check_icons.update(icons)
            for icon in icons:
                key='icon:'+icon
                if len(samples[key])<2:samples[key].append([gid,e.clock,e.actor,e.text,True])
        plain=ADDRESS.sub(' ',e.text)
        for m in TERMS.finditer(plain):
            key=m.group().casefold();terms[key]+=1
            if len(samples[key])<2:samples[key].append([gid,e.clock,e.actor,e.text,bool(recent)])
    return all_icons,check_icons,terms,dict(samples)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--limit',type=int,default=15000)
    parser.add_argument('--jobs',type=int,default=8)
    parser.add_argument('--report',type=Path,default=ROOT/'AppData/critical-info/symbols.json')
    args=parser.parse_args()
    if args.limit<1 or args.jobs<1:parser.error('--limit and --jobs must be positive')
    detector_path=ROOT/'source/core/critical_info.py';parser_path=ROOT/'source/core/log_parser.py'
    detector_digest=sha256(detector_path.read_bytes()).hexdigest();parser_digest=sha256(parser_path.read_bytes()).hexdigest()
    with closing(sqlite3.connect((CORPUS/'manifest.sqlite3').resolve().as_uri()+'?mode=ro', uri=True)) as db:
        rows=list(db.execute("select id,sha256 from logs where status='saved' order by ((id * 2654435761) % 2147483647) limit ?",(args.limit,)))
    ids=[x[0] for x in rows]
    dataset_digest=sha256(''.join(f'{gid}\t{digest}\n' for gid,digest in sorted(rows)).encode('utf-8')).hexdigest()
    all_icons=Counter();check_icons=Counter();terms=Counter();examples=defaultdict(list)
    with concurrent.futures.ProcessPoolExecutor(max_workers=args.jobs) as pool:
        for i,(a,b,c,d) in enumerate(pool.map(one,ids,chunksize=25),1):
            all_icons.update(a);check_icons.update(b);terms.update(c)
            for k,v in d.items():examples[k].extend(v[:max(0,5-len(examples[k]))])
            if i%5000==0:print(i,flush=True)
    if sha256(detector_path.read_bytes()).hexdigest()!=detector_digest or sha256(parser_path.read_bytes()).hexdigest()!=parser_digest:raise RuntimeError('Parser or detector changed during mining')
    result={'games':len(ids),'detector_sha256':detector_digest,'parser_sha256':parser_digest,'dataset_sha256':dataset_digest,'all_icons':all_icons.most_common(),'check_icons':check_icons.most_common(),'check_icon_examples':{k:v for k,v in examples.items() if k.startswith('icon:')},'terms':[[x,n,examples[x]] for x,n in terms.most_common()]}
    args.report.parent.mkdir(parents=True,exist_ok=True)
    args.report.write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf8')
    print('done',flush=True)

if __name__=='__main__':main()
