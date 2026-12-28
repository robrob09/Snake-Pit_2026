import re,json
KINDS=['check','check_report','check_denial','check_retract','role','role_report','role_retract','dispute','freeze']
GAME_SCHEMA={'type':'object','properties':{'events':{'type':'array','items':{'type':'object','properties':{'idx':{'type':'integer'},'kind':{'type':'string','enum':KINDS},'subject':{'type':'string'},'value':{'type':'string'},'polarity':{'type':'string','enum':['+','-']},'source':{'type':'string'}},'required':['idx','kind','subject','value','polarity','source'],'additionalProperties':False}},'ambiguous':{'type':'array','items':{'type':'integer'}}},'required':['events','ambiguous'],'additionalProperties':False}
FORUM_SCHEMA={'type':'object','properties':{'decision_post':{'type':'string'},'author':{'type':'string'},'outcomes':{'type':'array','items':{'type':'object','properties':{'party':{'type':'string'},'result':{'type':'string'},'rule_sanction':{'type':'string'}},'required':['party','result','rule_sanction'],'additionalProperties':False}},'reasoning':{'type':'string'},'exceptions':{'type':'string'},'uncertainties':{'type':'string'}},'required':['decision_post','author','outcomes','reasoning','exceptions','uncertainties'],'additionalProperties':False}
def constrained_schema(item,schema):
    # Syntactic guard, not a correctness guarantee: only observable message IDs and roster.
    s=json.loads(json.dumps(schema)); prop=s['properties']
    if item['task']=='game':
        rs=item['rows']; roster=set()
        for r in rs:
            if r['kind']=='start' and 'В игре участвуют:' in r['text']:
                roster.update(x.strip().rstrip('.') for x in r['text'].split('В игре участвуют:',1)[1].split(','))
        if not roster: roster={r['actor'] for r in rs if r['kind']=='chat' and r['actor']}
        roster=sorted(roster|{'?'})
        p=prop['events']['items']['properties'];p['idx']={'type':'integer','enum':[item['target_idx']] if 'target_idx' in item else [r['idx'] for r in rs if r['kind']=='chat']};p['subject']={'type':'string','enum':roster};p['source']={'type':'string','enum':roster};p['value']={'type':'string','enum':['honest','mafia','commissioner','sergeant','doctor','maniac','boss','child','guard','advocate','hooligan','sheriff','freeze','?']}
        prop['ambiguous']['items']=p['idx']
    else:
        matches=re.findall(r'^ПОСТ (\d+) \| (.*?) \| ',item['input'],re.M)
        prop['decision_post']={'type':'string','enum':[n for n,_ in matches]+['?']};prop['author']={'type':'string','enum':sorted({a for _,a in matches}|{'?'})}
    return s

