"""Real container checks of exported sealed SDK agents, one per SDK. Needs Docker and network access for the prepare step
(PyPI wheels); set FOUNDRY_DOCKER_CHECK=1 to run. Without it the test FAILS with SDK_NOT_RUN (never skips), so a check
that did not run cannot be read as a pass. No model is called: the run container has no network."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from .dependencies import cores, write_blobs
from .engine import Engine

sys.path.insert(0, str(Path(__file__).absolute().parents[1]))
from tests import test_sdk_entry as t

CREW = {'pyproject.toml': t.project('crewai==1.15.30'), 'src/brief/__init__.py': b'',
        'src/brief/crew.py': b'from crewai import Agent, Crew, Task\nfrom crewai.project import CrewBase, agent, crew, task\n\n'
                             b'@CrewBase\nclass Brief:\n    agents_config = "config/agents.yaml"\n    tasks_config = "config/tasks.yaml"\n\n'
                             b'    @agent\n    def researcher(self) -> Agent:\n        return Agent(config=self.agents_config["researcher"], llm="gpt-4o-mini")\n\n'
                             b'    @task\n    def research(self) -> Task:\n        return Task(config=self.tasks_config["research"])\n\n'
                             b'    @crew\n    def crew(self) -> Crew:\n        return Crew(agents=self.agents, tasks=self.tasks)\n',
        'src/brief/config/agents.yaml': b'researcher:\n  role: Researcher of {topic}\n  goal: Facts for {year}\n  backstory: Careful.\n',
        'src/brief/config/tasks.yaml': b'research:\n  description: Research {topic}\n  expected_output: Bullets\n  agent: researcher\n'}
AGENTS = {'openai-agents': t.OPENAI, 'pydantic-ai': t.PYDANTIC, 'google-adk': t.ADK, 'crewai': CREW, 'langgraph': t.LANGGRAPH_SRC}


class ContainerCheck(unittest.TestCase):
    def test_each_sdk_imports_and_its_guard_refuses_before_the_network(self):
        if os.environ.get('FOUNDRY_DOCKER_CHECK') != '1':
            raise AssertionError('SDK_NOT_RUN: FOUNDRY_DOCKER_CHECK not set; container checks did not run and are not a pass')
        for name, blobs in AGENTS.items():
            with self.subTest(name), tempfile.TemporaryDirectory(prefix='foundry-container-') as tmp, \
                    patch.object(cores, 'shield', return_value=cores.unavailable('Shield', 'container test')), \
                    patch.object(cores, 'loop', return_value=cores.unavailable('Loop', 'container test')):
                root = Path(tmp); write_blobs(root / 'input', blobs); engine = Engine(root / 'work')
                try:
                    row = engine.prepare(root / 'input', 3 if name == 'openai-agents' else 200,
                                         reject_blank=True, reject_invisible=True, output_limit=128, max_turns=2 if name == 'openai-agents' else None,
                                         agent_policy=dict(max_output_tokens=64, max_tool_calls=1, tools={'weather': {'city': 16}},
                                                           handoffs=['billing']) if name == 'openai-agents' else None)
                    job = row['id']
                    engine.approve(job, 'APPROVE ' + row['plan_hash'], engine.review(job)['token']); engine.apply(job); engine.verify(job)
                    engine.export(job, root / 'out')
                    check = engine.run_container_check(job)
                    self.assertEqual((check['outcome'], check.get('findings'), check['native_sdk_execution']),
                                     ('GUARD_OBSERVED_IN_CONTAINER', [], 'RUN_IN_CONTAINER_NO_NETWORK'), check)
                    import json
                    observed = json.loads(Path(check['file']).read_bytes())['child']
                    self.assertTrue(observed['bad'] and all(p['network_attempts'] == 0 for p in observed['bad']))
                    self.assertEqual(observed['output_probes'], ['preserved', 'rejected', 'rejected', 'rejected'])
                finally:
                    engine.close()


if __name__ == '__main__':
    unittest.main()
