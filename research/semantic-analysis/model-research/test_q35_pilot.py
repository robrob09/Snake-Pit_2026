import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
import run_pilot as run


class PublicPilot(unittest.TestCase):
    def test_prefix_no_truncation_or_future(self):
        games={x['id']:x for x in run.items_for_run() if x['task']=='game'}
        for item in run.items_for_run(True):
            gid,anchor=item['id'].split(':')
            self.assertEqual(item['rows'],[r for r in games[gid]['rows'] if r['idx']<=int(anchor)])
            req=run.packet(item,'test',0)
            schema=req['response_format']['json_schema']['schema']['properties']
            self.assertEqual(schema['events']['items']['properties']['idx']['enum'],[int(anchor)])
            self.assertEqual(schema['ambiguous']['items']['enum'],[int(anchor)])
            self.assertTrue(req['chat_template_kwargs']['enable_thinking'])
            self.assertFalse(req['cache_prompt'])
            self.assertNotRegex(json.dumps(req),r'"(max_tokens|n_predict|max_completion_tokens|maxLength|maxItems)"')

    def test_recover_and_validate_post(self):
        case=next(x for x in run.items_for_run() if x['task']=='forum')
        answers=[]
        def complete(body):
            post,author=run.re.findall(r'^ПОСТ (\d+) \| (.*?) \| ',case['input'],run.re.M)[0]
            result=dict(decision_post=post,author=author if answers else 'Чужой автор',outcomes=[],
                        reasoning='данные',exceptions='пусто',uncertainties='неизвестно')
            answers.append(body)
            msg=dict(reasoning_content='изолированная имитация',content=json.dumps(result))
            return (dict(usage=dict(prompt_tokens=21,completion_tokens=40000),timings={},
                         choices=[dict(message=msg,finish_reason='stop')]),
                    dict(seconds=1,peak_rss=1,min_available=1000,max_gpu=1,max_temp=1))
        server=SimpleNamespace(name='test',server_facts=dict(model='test',context=65536,
            gguf_sha256=run.CARD['sha256']),length=65536,format_cost=lambda m:21,complete=complete)
        with tempfile.TemporaryDirectory() as root:
            path=Path(root)
            rejected=run.process(server,case,path)
            self.assertEqual(rejected['status'],'error')
            self.assertIn('неверная пара пост/автор',rejected['errors'])
            valid=run.process(server,case,path)
            self.assertEqual(valid['status'],'ok')
            self.assertEqual(run.process(None,case,path),valid)
            self.assertEqual(len(answers),2)
            with self.assertRaises(ValueError):
                run.process(None,dict(case,input=case['input']+'!'),path)


if __name__=='__main__':
    unittest.main()
