"""Conservative event-match evaluation on historical dev labels, plus actual resource/timing summaries."""
import collections, json, statistics, sys, unicodedata
from pathlib import Path
ROOT=Path(__file__).resolve().parents[3]; OUT=ROOT/'AppData/semantic-analysis/model-pilot-20261223'
def norm(v): return unicodedata.normalize('NFKC',str(v)).strip().casefold().replace('ё','е')
def key(e): return (e['idx'],e['kind'],norm(e['subject']),norm(e['value']),e['polarity'])
def rows(path): return [json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []
def quantile(v,p):
    if not v:return None
    x=sorted(v);return round(x[min(len(x)-1,int((len(x)-1)*p+0.5))],3)
def summary(v):return {'n':len(v),'mean':round(statistics.mean(v),3) if v else None,'p50':quantile(v,.5),'p95':quantile(v,.95),'max':max(v) if v else None}
def metric(tp,fp,fn):
    p=tp/(tp+fp) if tp+fp else None;r=tp/(tp+fn) if tp+fn else None
    return {'tp':tp,'fp':fp,'fn':fn,'precision':p,'recall':r,'f1':2*p*r/(p+r) if p is not None and r is not None and p+r else 0}
def evaluate(directory):
    gold=json.loads((OUT/'game-gold.json').read_text(encoding='utf-8')); forum=json.loads((OUT/'forum-gold.json').read_text(encoding='utf-8')); items={i['id']:i for i in json.loads((OUT/'inputs.json').read_text(encoding='utf-8'))}
    supplement=json.loads((Path(__file__).with_name('supplemental_gold.json')).read_text(encoding='utf-8')); assert not set(gold)&set(supplement)
    for k,g in supplement.items():
        idxs={r['idx'] for r in items[k]['rows']}; assert len(idxs)==g['expected_public_rows']; assert all(e['idx'] in idxs and all(i in idxs for i in e['evidence']) for e in g['events'])
    gold.update(supplement)
    if json.loads((directory/'config.json').read_text(encoding='utf-8')).get('window_manifest'):
        gold=json.loads((OUT/'window-gold.json').read_text(encoding='utf-8'));items={i['id']:i for i in json.loads((OUT/'windows.json').read_text(encoding='utf-8'))}
    raw=rows(directory/'outputs.jsonl');last={r['id']:r for r in raw};rs=list(last.values()); resources=rows(directory/'resources.jsonl');sessions=rows(directory/'sessions.jsonl'); per=[]; total=collections.Counter(); by_kind=collections.defaultdict(collections.Counter); forump=[]
    for r in rs:
        if r['task']=='forum':
            g=forum[r['id']];p=r.get('parsed',{});forump.append({'id':r['id'],'status':r['status'],'gold_post':g['post_id'],'predicted_post':p.get('decision_post'),'post_correct':str(p.get('decision_post'))==g['post_id'],'author_correct':norm(p.get('author'))==norm(g['author']),'gold_outcome':g['outcome_in_post'],'predicted_outcomes':p.get('outcomes'),'reasoning':p.get('reasoning'),'exceptions':p.get('exceptions'),'uncertainties':p.get('uncertainties')});continue
        if r['id'] not in gold:continue
        g=gold[r['id']]; p=r.get('parsed',{}); pred=p.get('events',[]) if r['status']=='ok' else []
        expected={key(e):e for e in g['events']}; observed=set(); c=collections.Counter(); tp=[];fp=[];invalid=[]; ambiguous=[]; duplicate=[]; idxs={x['idx'] for x in items[r['id']]['rows']}; duplicates=dict(g['duplicates'])
        for e in pred:
            try: k=key(e)
            except Exception: invalid.append(e);c['fp']+=1;continue
            if e['idx'] not in idxs: invalid.append(e);c['invalid_idx']+=1
            if k in expected and k not in observed:
                c['tp']+=1;observed.add(k);tp.append(e);by_kind[e['kind']]['tp']+=1
                if expected[k]['source']!='?':
                    c['source_evaluable']+=1;c['source_correct']+=norm(e.get('source'))==norm(expected[k]['source'])
            elif e['idx'] in g['ambiguous']:
                c['ambiguous_predictions']+=1;ambiguous.append(e)
            elif e['idx'] in duplicates and (duplicates[e['idx']],*k[1:]) in expected:
                c['duplicate_predictions']+=1;duplicate.append(e)
            else: c['fp']+=1;fp.append(e);by_kind[e['kind']]['fp']+=1
        missed=[e for k,e in expected.items() if k not in observed];c['fn']=len(missed)
        for e in missed:by_kind[e['kind']]['fn']+=1
        c['ambiguous_gold']=len(g['ambiguous']);c['ambiguous_marked']=len(set(p.get('ambiguous',[]))&set(g['ambiguous']));total.update(c)
        per.append({'id':r['id'],'status':r['status'],'gold':len(expected),'metrics':dict(c),'tp':tp,'fp':fp,'fn':missed,'ambiguous_pred':ambiguous,'duplicates':duplicate,'invalid':invalid})
    def timing(sub):
        used=[r for r in sub if r.get('response',{}).get('timings')];return {'requests':len(sub),'statuses':dict(collections.Counter(r['status'] for r in sub)),'elapsed_s':summary([r['elapsed_s'] for r in sub]),'prompt_tps':summary([r['response']['timings']['prompt_per_second'] for r in used]),'decode_tps':summary([r['response']['timings']['predicted_per_second'] for r in used]),'prompt_tokens':summary([r['response']['usage']['prompt_tokens'] for r in used]),'output_tokens':summary([r['response']['usage']['completion_tokens'] for r in used])}
    baseline=[s['baseline'] for s in sessions if 'baseline' in s]; b=min([s.get('gpu_used_mib',0) for s in baseline],default=0)
    report={'run':directory.name,'counts':len(raw),'unique_requests':len(rs),'game_quality':metric(total['tp'],total['fp'],total['fn']),'gold_games_attempted':len(per),'other_game_counts':dict(total),'by_kind':{k:metric(v['tp'],v['fp'],v['fn']) for k,v in by_kind.items()},'timing':{k:timing([r for r in rs if (k=='all' or r['task']==k or r['group']==k)]) for k in ['all','game','forum','uniform','stress']},'resources':{'baseline':baseline,'rss_peak_mib':max([r.get('peak_rss_mib',0) for r in resources+rs],default=0),'private_peak_mib':max([r.get('private_mib',0) for r in resources+rs],default=0),'available_min_mib':min([r.get('available_mib',999999) for r in resources+rs],default=None),'gpu_global_peak_mib':max([r.get('gpu_used_mib',0) for r in resources+rs],default=0),'gpu_global_delta_approx_mib':max([r.get('gpu_used_mib',0) for r in resources+rs],default=0)-b,'gpu_temp_peak_c':max([r.get('gpu_temp_c',0) for r in resources+rs],default=0)},'forum_post_match':sum(p['post_correct'] for p in forump),'forum_author_match':sum(p['author_correct'] for p in forump),'forum_count':len(forump),'forum_predictions_for_manual_review':forump,'per_game':per}
    times=report['timing']['uniform']['elapsed_s']; report['attempt_only_projected_archive_days_24h_uniform']=times['mean']*118987/86400 if times['mean'] else None
    report['warning']='Attempt-only time is NOT time to produce usable labels; invalid JSON, context failures, quality and retries counted separately. Historical development and manually reviewed supplement, not independent test.'
    (directory/'evaluation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:v for k,v in report.items() if k not in ['per_game','forum_predictions_for_manual_review','by_kind']},ensure_ascii=False,indent=2))
if __name__=='__main__':
    for path in (OUT/'runs').iterdir():
        if path.is_dir() and (len(sys.argv)==1 or path.name in sys.argv[1:]): evaluate(path)
