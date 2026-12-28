"""Compare full game vs oracle windows only on shared target anchors; no population inference."""
import collections, json
import evaluate_pilot as e
def main():
    d=e.OUT/'runs'; full={x['id']:x for x in e.rows(d/'qwen35-4b-q4-v3-16k/outputs.jsonl')}; win={x['id']:x for x in e.rows(d/'qwen35-4b-q4-v3-windows-8k/outputs.jsonl')};g=json.loads((e.OUT/'window-gold.json').read_text(encoding='utf-8'));common=[k for k in g if k in win and k.split(':')[0] in full];result={'common_windows':len(common),'ids':common}
    for name,rs in [('full',full),('window',win)]:
        c=collections.Counter()
        for k in common:
            gid,idx=k.split(':');idx=int(idx);ref=g[k];row=rs[gid if name=='full' else k]; expect={e.key(x) for x in ref['events']};pred={e.key(x) for x in row.get('parsed',{}).get('events',[]) if x['idx']==idx} if row['status']=='ok' else set();c['tp']+=len(expect&pred);c['fn']+=len(expect-pred);c['fp']+=len(pred-expect) if not ref['ambiguous'] else 0
        result[name]=e.metric(c['tp'],c['fp'],c['fn'])
    (e.OUT/'paired-window.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8');print(json.dumps(result,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
