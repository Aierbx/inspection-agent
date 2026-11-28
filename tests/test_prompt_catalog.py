from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from types import SimpleNamespace
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.main import app


class PromptCatalogTests(TestCase):
    def test_catalog_contains_actual_prompts_tools_and_no_fabricated_history(self):
        with TemporaryDirectory() as directory:
            settings = SimpleNamespace(SESSION_DB_PATH=Path(directory)/'sessions.db')
            with patch.object(app.state, 'settings', settings, create=True):
                client = TestClient(app)
                response = client.get('/workbench/prompts')
                self.assertEqual(response.status_code, 200)
                first = response.json()
                second = client.get('/workbench/prompts').json()
            keys = {p['key'] for p in first['prompts']}
            self.assertTrue({'chat', 'single', 'planner', 'retriever', 'writer', 'auditor', 'controller'} <= keys)
            self.assertEqual(first, second)
            for prompt in first['prompts']:
                self.assertEqual(len(prompt['versions']), 1)
                self.assertTrue(prompt['versions'][0]['content'])
                self.assertEqual(len(prompt['versions'][0]['sha256']), 64)
            self.assertIn('search_knowledge_base_tool', [t['function']['name'] for t in first['tools']])
            self.assertIn('update_report', [t['function']['name'] for t in first['tools']])

    def test_snapshots_keep_real_changes_without_duplicate_versions(self):
        from app.prompt_catalog import snapshot_prompts
        with TemporaryDirectory() as directory:
            path = Path(directory)/'db.sqlite'
            entry = dict(key='chat',name='Chat',desc='test',content='original')
            snapshot_prompts(path,[entry])
            changed = snapshot_prompts(path,[{**entry,'content':'changed'}])[0]
            self.assertEqual([v['content'] for v in changed['versions']], ['changed','original'])
            again = snapshot_prompts(path,[{**entry,'content':'changed'}])[0]
            self.assertEqual(changed,again)
