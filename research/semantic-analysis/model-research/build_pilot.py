"""Reproducible *historical development* pilot. Never reads sealed DB/reserve.

Old whole-game gold is reused as historical gold, not a new independent test.
Only public rows are exported; gold is written separately from model inputs.
"""
import csv, hashlib, json, random, re, sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
WORK = ROOT / 'AppData/critical-info/goal-20261220'
OUT = ROOT / 'AppData/semantic-analysis/model-pilot-20261223'
RULES = ROOT / 'research/semantic-analysis/rules-research'
CASE_IDS = ['C02','C05','C06','C18','C22','C26','C28','C40','C46','C47','C50','C54']

def digest(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()

def write(name, obj):
    (OUT / name).write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding='utf-8')

def load_old_gold():
    gold = {}
    for path in [WORK/'development-labels.txt', WORK/'development-extra-labels.txt']:
        for line in path.read_text(encoding='utf-8-sig').splitlines():
            line = line.strip()
            if not line or line.startswith('#'): continue
            if line.startswith('@'):
                ident, count = map(int,line[1:].split())
                case = gold[ident] = {'expected_public_rows':count,'events':[], 'ambiguous':[], 'duplicates':[], 'source':path.name}
            elif line.startswith('?'):
                case['ambiguous'] += [int(i) for i in line[1:].split(',') if i]
            elif line.startswith('='):
                case['duplicates'] += [list(map(int,p.split(':'))) for p in line[1:].split(',')]
            else:
                idx,kind,subject,value,polarity,source,evidence,note = line.split('|',7)
                for tar in subject.split('&'):
                    case['events'].append(dict(idx=int(idx),kind=kind,subject=tar,value=value,polarity=polarity.strip(),source=source,evidence=[int(i) for i in evidence.split(',') if i],note=note))
    return gold

def main():
    OUT.mkdir(parents=True,exist_ok=True)
    c=sqlite3.connect((WORK/'public-work.sqlite3').as_uri()+'?mode=ro', uri=True)
    c.row_factory=sqlite3.Row
    gold=load_old_gold(); items=[]
    # Explicit historical dev games, validated against original public idx and count.
    # Additional fixed RNG metadata sample for representative performance; no quality labels claimed.
    rng=random.Random(20261223)
    pool=[dict(r) for r in c.execute('SELECT id,street,players,public_rows,day FROM games ORDER BY id')]
    for g in pool: g['stratum']=('short' if g['public_rows']<90 else 'medium' if g['public_rows']<250 else 'long')
    performance=[]
    for street in ['ul1','ul2','ul3','ul4','ul5']:
        for size in ['short','medium','long']:
            eligible=[g for g in pool if g['street']==street and g['stratum']==size and g['id'] not in gold]
            if eligible: performance.append(rng.choice(eligible)['id'])
    # Separate uniform sample for archive throughput (not enriched-quality set).
    uniform=[x['id'] for x in rng.sample([g for g in pool if g['id'] not in gold and g['id'] not in performance],20)]
    for gid in list(gold)+performance+uniform:
        meta=dict(c.execute('SELECT id,sha256,day,street,players,public_rows FROM games WHERE id=?',(gid,)).fetchone())
        rows=[dict(r) for r in c.execute('SELECT idx,kind,clock,turn,phase,actor,target,text FROM events WHERE game_id=? ORDER BY idx',(gid,))]
        assert len(rows)==meta['public_rows'] and len({r['idx'] for r in rows})==len(rows)
        # Role information from structured historical proxy columns is deliberately excluded.
        assert not any(r['kind'] in {'private_chat','night_detail'} for r in rows)
        idxmap={r['idx']:r for r in rows}
        if gid in gold:
            lab=gold[gid]; assert len(rows)==lab['expected_public_rows']
            for e in lab['events']:
                assert e['idx'] in idxmap and all(i in idxmap and i<=e['idx'] for i in e['evidence'])
                if e['subject']=='@': e['subject']=idxmap[e['idx']]['actor']
                if e['source']=='@': e['source']=idxmap[e['idx']]['actor']
                e['anchor_text']=idxmap[e['idx']]['text']
                e['speaker']=idxmap[e['idx']]['actor']
            assert all(i in idxmap for i in lab['ambiguous'])
        # Each line keeps original index. Actor is mandatory on chat, system rows retain kind.
        # Public whisper is an observed channel event; never attempt to recover contents.
        lines=[f"{r['idx']} [{r['actor'] if r['kind']=='chat' else r['kind']}] {r['text']}" for r in rows]
        items.append({'id':str(gid),'task':'game','group':'gold' if gid in gold else 'uniform' if gid in uniform else 'stress','meta':meta,'rows':rows,'input':'\n'.join(lines)})
    c.close()
    snapshot=json.loads((ROOT/'AppData/semantic-analysis/rules-research-20261223/forum-probe.json').read_text(encoding='utf-8'))
    lookup={p['pid']:(t,p) for t in snapshot['topics'] for p in t['posts']}
    cases=list(csv.DictReader((RULES/'CASE_REGISTER.tsv').open(encoding='utf-8-sig'),delimiter='\t'))
    cg={}
    for case in cases:
        if case['case_id'] not in CASE_IDS: continue
        t,p=lookup[case['post_id']]; assert str(p['pid'])==case['post_id'] and p['author']==case['author']
        raw='\n\n'.join(f"ПОСТ {q['pid']} | {q['author']} | {q['date']} | {'; '.join(q['badges'])}\n{q['text']}" for q in t['posts'])
        items.append({'id':case['case_id'],'task':'forum','group':'gold','meta':{'title':t['title'],'url':t['canonical'],'posts':len(t['posts'])},'input':raw})
        cg[case['case_id']]={k:case[k] for k in ['post_id','outcome_in_post','finding_paraphrase','limits_or_exception','author','post_url','evidence_grade']}
        cg[case['case_id']]['verdict_text']=p['text']
    write('inputs.json',items); write('game-gold.json',gold); write('forum-gold.json',cg)
    write('manifest.json',{'scope':'historical dev, no independence','seed':20261223,'inputs_sha256':digest(items),'gold_sha256':digest(gold),'forum_gold_sha256':digest(cg),'groups':{k:sum(i['group']==k for i in items) for k in ['gold','uniform','stress']},'game_gold_count':len(gold),'game_gold_events':sum(len(v['events']) for v in gold.values()),'forum_gold_count':len(cg),'population_rows':len(pool),'uniform_ids':uniform,'stress_ids':performance,'game_ids':list(gold)})
    print((OUT/'manifest.json').read_text(encoding='utf-8'))

if __name__=='__main__': main()
