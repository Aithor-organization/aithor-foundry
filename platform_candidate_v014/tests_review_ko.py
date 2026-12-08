"""The Korean review says the plan's statements in Korean; the plan, its hash and the English review are unchanged."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from . import review_ko, review_view
from .dependencies import cores
from .engine import Engine

FILES = {'pyproject.toml': b'[project]\nname = "demo"\nversion = "1.0.0"\ndependencies = ["openai-agents==0.23.1", "httpx>=0.27"]\n',
         'agent.py': b'from agents import Agent\n\nLOGO = "images/logo.png"\ntriage = Agent(name="triage", instructions="Route.")\n',
         'images/logo.png': b'\x89PNG', 'frontend/App.tsx': b'export {}\n'}


class KoreanReview(unittest.TestCase):
    def test_statements_are_said_in_korean_and_the_plan_is_the_same(self):
        with tempfile.TemporaryDirectory() as name, patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'unit test')), \
                patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'unit test')):
            folder = Path(name) / 'in'
            for path, data in FILES.items(): (folder / path).parent.mkdir(parents=True, exist_ok=True); (folder / path).write_bytes(data)
            engine = Engine(Path(name) / 'ws'); job = engine.prepare(folder, 200)
            try:
                job = job if type(job) is str else job.get('job') or job.get('id')
                ko, en = review_view.build(engine, job, 'ko'), review_view.build(engine, job, 'en')
                text, english = review_view.plain(ko), review_view.plain(en)
                for words in ('foundry_entry.py 추가: 텍스트의 종류와 길이를 검사한 뒤 agent:triage(object)을 호출합니다',
                              'frontend/ (웹 프론트엔드 폴더, 읽지 않음)', '넣음: images/logo.png', '원래 파일 전부 (바이트 그대로)',
                              'A — 원래 플랫폼 소스', '  - httpx>=0.27'):
                    self.assertIn(words, text)
                self.assertIn('added foundry_entry.py: checks the text', english)  # the English review is as before
                self.assertIn('Plan hash: ' + engine.get(job)['plan_hash'], text)
                self.assertIn('Plan hash: ' + engine.get(job)['plan_hash'], english)  # one plan, whichever language shows it
            finally: engine.close()  # Windows cannot delete the workspace while its ledger is open

    def test_an_unknown_statement_is_shown_as_written(self):
        self.assertEqual(review_ko.say('something new; RAW_FILES_UNSUPPORTED'), 'something new; RAW_FILES_UNSUPPORTED')
        self.assertEqual(review_ko.say('pictures and assets folder, not read; kept: a.png; named by agent.py'),
                         '그림·자산 폴더, 읽지 않음; 넣음: a.png; agent.py에서 이름으로 가리킴')


if __name__ == '__main__':
    unittest.main()
