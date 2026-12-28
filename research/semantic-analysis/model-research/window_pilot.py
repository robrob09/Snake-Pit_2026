"""Diagnostic high-recall candidate gate and shorter causal windows.
Gold-positive sampling is ORACLE classification only, not an end-to-end pass.
All ordinary chat still needs a first-stage classifier or random audit.
"""
import collections, json, random, re, hashlib
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; OUT=ROOT/'AppData/semantic-analysis/model-pilot-20261223'
rx=re.compile(r'(?iu)(?:\b(?:ч{1,4}|чч|м|б|мир|мирок|маф\w*|ман\w*|босс?\w*|ком\w*|камесар\w*|коп\w*|серж\w*|врач\w*|док\w*|леч\w*|мор[ао]з\w*|мороз\w*|лже\w*|пров\w*|чек\w*|вскр\w*|откат\w*|чест\w*|чиж\w*|хул\w*|адв\w*|тел[оа]\w*|всб|сын\w*|доч\w*|шериф\w*|нинзя\w*|ниндзя\w*|якудз\w*)\b|\{(?:doktor|komissar|sergeant|boss)\})')
def lexical(r):return r['kind']=='chat' and bool(rx.search(re.sub(r'(?iu)(?:to|private)\[[^]]+\]','',r['text'])))
def candidates(rows):
    out=set(); last_keyword=-1000; last_boundary=-1000
    for r in rows:
        idx=r['idx']; text=r['text']; body=re.sub(r'(?iu)(?:to|private)\[[^]]+\]','',text)
        if r['kind'] in {'phase','close'}:last_boundary=idx
        if r['kind']!='chat':continue
        hit=lexical(r)
        if hit or idx-last_keyword<=5 or idx-last_boundary<=4:out.add(idx)
        if hit:last_keyword=idx
    return out
def main():
    items=[i for i in json.loads((OUT/'inputs.json').read_text(encoding='utf-8')) if i['task']=='game']; gold=json.loads((OUT/'game-gold.json').read_text(encoding='utf-8'))|json.loads(Path(__file__).with_name('supplemental_gold.json').read_text(encoding='utf-8'))
    rng=random.Random(20261224); totals=collections.Counter(); by_kind=collections.Counter(); misses=[]; windows=[]; labels={}; positives=[]; negatives=[]; ambiguous=[]
    for i in items:
        cid=candidates(i['rows']); lex={r['idx'] for r in i['rows'] if lexical(r)};n=sum(r['kind']=='chat' for r in i['rows']);totals[i['group']+'_chat']+=n;totals[i['group']+'_candidate']+=len(cid);totals[i['group']+'_lexical']+=len(lex)
        if i['id'] not in gold:continue
        g=gold[i['id']]; byidx=collections.defaultdict(list)
        for e in g['events']:
            byidx[e['idx']].append(e);totals['positive_atoms']+=1;totals['positive_atoms_covered']+=e['idx'] in cid;totals['positive_atoms_lexical']+=e['idx'] in lex;by_kind[e['kind']+'_total']+=1;by_kind[e['kind']+'_covered']+=e['idx'] in cid
            if e['idx'] not in cid:misses.append({'id':i['id'],'idx':e['idx'],'kind':e['kind'],'text':e.get('anchor_text','')})
        for idx in byidx:positives.append((i,idx,byidx[idx],False))
        for idx in g['ambiguous']:ambiguous.append((i,idx,[],True))
        excluded=set(byidx)|set(g['ambiguous'])|{x[0] for x in g['duplicates']}
        for idx in sorted(cid-excluded):negatives.append((i,idx,[],False))
    # Keep one representative for each class, then deterministic random positive anchors.
    selected=[]; kinds=set()
    for z in positives:
        k=z[2][0]['kind']
        if k not in kinds:kinds.add(k);selected.append(z)
    remaining=[z for z in positives if z not in selected]; selected+=rng.sample(remaining,min(13,len(remaining)))
    selected+=rng.sample(negatives,10)+rng.sample(ambiguous,5)
    for i,idx,events,amb in selected:
        rs=[r for r in i['rows'] if r['idx']<=idx]; previous=rs[-60:]; start=[r for r in rs if r['kind'] in {'start','roles'} and r not in previous]; rs=start+previous
        lines=[f"{r['idx']} [{r['actor'] if r['kind']=='chat' else r['kind']}] {r['text']}" for r in rs]
        id_=f"{i['id']}:{idx}"; windows.append({'id':id_,'task':'game','group':'window','meta':i['meta'],'rows':rs,'target_idx':idx,'input':'\n'.join(lines)+f'\nАНАЛИЗИРУЙ ТОЛЬКО СТРОКУ {idx}; предыдущие строки — контекст.'});labels[id_]={'expected_public_rows':len(rs),'events':events,'ambiguous':[idx] if amb else [],'duplicates':[],'scope':'oracle positive or sampled historical negative/ambiguous'}
    for n,o in [('windows.json',windows),('window-gold.json',labels),('window-gate.json',{'counts':dict(totals),'by_kind':dict(by_kind),'misses':misses,'window_count':len(windows),'input_sha256':hashlib.sha256(json.dumps(windows,ensure_ascii=False,sort_keys=True).encode()).hexdigest(),'limitation':'Historical dev; target selected using gold, not full-game end-to-end. Gate built independently of specific IDs, not tested prospectively.'})]: (OUT/n).write_text(json.dumps(o,ensure_ascii=False,indent=2),encoding='utf-8')
    print((OUT/'window-gate.json').read_text(encoding='utf-8'))
if __name__=='__main__':main()
