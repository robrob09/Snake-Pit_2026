"""Join reviewed notes to exact public post metadata and make a research manifest.

No inference of verdicts from keywords. CASE_NOTES.tsv is the human-reviewed
input; direct probe text stays in ignored AppData. No game logs are fetched.
"""
import argparse
import csv
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

HERE = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('probe', type=Path)
    ap.add_argument('--out', type=Path, required=True)
    args = ap.parse_args()
    data = json.loads(args.probe.read_text(encoding='utf-8'))
    if not data.get('complete') or data['errors']:
        raise SystemExit('Probe incomplete or contains errors: review before generating register')
    if args.out.exists() and any((args.out / x).exists() for x in ('CASE_REGISTER.tsv','PROBE_MANIFEST.json','FORUM_EXPOSURE.json')):
        raise SystemExit('Refusing to overwrite an existing research artifact')
    args.out.mkdir(parents=True, exist_ok=True)
    posts = {}
    topic_index = []
    exposure = set()
    for topic in data['topics']:
        topic_id = parse_qs(urlsplit(topic['canonical']).query).get('id',[None])[0]
        if not topic_id:
            raise ValueError(f'No canonical topic id: {topic["canonical"]}')
        games = sorted({g for p in topic['posts'] for g in p['games_linked']},key=int)
        exposure.update(games)
        topic_index.append({'topic_id':topic_id,'topic_url':topic['canonical'],
                            'requested':topic['requested'],'selection':topic['selection'],
                            'section_title':topic['title'],'first_post_date':topic['posts'][0]['date'],
                            'post_count':len(topic['posts']),'more_pages':topic.get('more_pages'),
                            'page_hashes':topic['pages'],'game_links_unverified':games})
        for post in topic['posts']:
            if post['pid'] in posts:
                raise ValueError(f'Duplicate post ID {post["pid"]}')
            posts[post['pid']] = (topic_id,topic,post,games)
    with (HERE/'CASE_NOTES.tsv').open(encoding='utf-8',newline='') as f:
        notes = list(csv.DictReader(f, delimiter='\t'))
    assert len({n['case_id'] for n in notes}) == len(notes)
    assert len({n['post_id'] for n in notes}) == len(notes)
    rows = []
    for n in notes:
        tid,topic,post,games = posts[n['post_id']]
        kind = n['kind']
        # Current forum badges are not a proof of historical employment.
        if kind == 'community_comment':
            grade = 'C_community_only'
        elif kind == 'historical_verdict' or not post['badges']:
            grade = 'B2_historical_moderation_context'
        else:
            grade = 'B1_named_official_case_or_procedure'
        rows.append(dict(n,topic_id=tid,topic_url=topic['canonical'],post_url=post['url'],
                         post_date_as_displayed=post['date'],author=post['author'],
                         badge_at_retrieval='; '.join(post['badges']),display_role_at_retrieval=post['display_role'],
                         evidence_grade=grade,access_date='2026-12-23',
                         topic_game_links_unverified=';'.join(games),
                         scope='forum_post_not_independent_game_replay'))
    with (args.out/'CASE_REGISTER.tsv').open('w',encoding='utf-8',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=list(rows[0]),delimiter='\t',lineterminator='\n')
        writer.writeheader(); writer.writerows(rows)
    write_json(args.out/'PROBE_MANIFEST.json',{'access_date':'2026-12-23',
        'retrieved_utc_executor':data['retrieved_utc'],'probe_path':str(args.probe),
        'probe_sha256':sha(args.probe),'notes_sha256':sha(HERE/'CASE_NOTES.tsv'),
        'probe_script_sha256':sha(HERE/'forum_probe.py'),'topic_count':len(topic_index),
        'page_count':sum(len(t['page_hashes']) for t in topic_index),'post_count':len(posts),
        'reviewed_evidence_rows':len(rows),'reviewed_topic_count':len({r['topic_id'] for r in rows}),
        'different_game_links_unverified':len(exposure),'errors':data['errors'],
        'listing_strata':data['strata'],'topics':topic_index,
        'scope_limit':'Purposeful recent/older and keyword sample, not probability sample; threads and game links not all adjudicated; no game replays; incomplete multi-page discussion is marked.'})
    write_json(args.out/'FORUM_EXPOSURE.json',{'access_date':'2026-12-23',
        'reason':'All numeric /log/ links found in entire probe, including allegations and other examples; conservatively block even unresolved/typo IDs from prospective evaluation. Raw texts may refer to other unlinked games; no guarantee of exhaustiveness.',
        'probe_sha256':sha(args.probe),'blocked_game_ids':[int(g) for g in sorted(exposure,key=int)]})
    print(f'{len(rows)} evidence records, {len({r["topic_id"] for r in rows})} topics; {len(posts)} unique posts, {len(exposure)} potential game links')


if __name__ == '__main__':
    main()
