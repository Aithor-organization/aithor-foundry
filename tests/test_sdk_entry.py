"""Sealed SDK agent profile: entry detection, the added foundry_entry.py, and the proof that nothing else changed.

Agent code is never imported here. The real-SDK run of the entry file is in the Docker check (docs: SDK_ENTRY_STATIC_DELIVERY.md).
"""
import ast
import json
import tempfile
import unittest
from pathlib import Path

from platform_candidate_v014 import profile, sdk_entry_profile as entry, sdk_entry_template as template
from platform_candidate_v014.dependencies import Blocked
from platform_candidate_v014.engine import Engine


def project(*deps):
    return ('[project]\nname = "demo"\nversion = "1.0.0"\ndependencies = [%s]\n' % ', '.join('"%s"' % d for d in deps)).encode()


OPENAI = {'pyproject.toml': project('openai-agents==0.23.1'),
          'agent.py': b'from agents import Agent, function_tool\n\n@function_tool\ndef weather(city: str) -> str:\n    return "sunny"\n\n'
                      b'billing = Agent(name="billing", instructions="Bills.")\n'
                      b'triage = Agent(name="triage", instructions="Route.", handoffs=[billing], tools=[weather])\n'}
PYDANTIC = {'pyproject.toml': project('pydantic-ai-slim[openai]==2.64.0'),
            'agent.py': b'from pydantic_ai import Agent\n\nextractor = Agent("openai:gpt-4.1-mini", instructions="Extract.")\n\n'
                        b'@extractor.tool_plain\ndef check(number: str) -> bool:\n    return len(number) == 12\n\n'
                        b'def extract(text: str):\n    return extractor.run_sync(text).output\n'}
ADK = {'pyproject.toml': project('google-adk==2.13.0'),
       'helper/__init__.py': b'from . import agent\n',
       'helper/agent.py': b'from google.adk.agents import Agent, SequentialAgent\n\n'
                          b'draft = Agent(name="draft", model="gemini-2.5-flash", instruction="Draft.")\n'
                          b'root_agent = SequentialAgent(name="pipeline", sub_agents=[draft])\n'}
CREWBASE = {'pyproject.toml': project('crewai==1.15.30'),
            'src/brief/__init__.py': b'',
            'src/brief/crew.py': b'from crewai import Agent, Crew, Task\nfrom crewai.project import CrewBase, agent, crew, task\n\n'
                                 b'@CrewBase\nclass Brief:\n    agents_config = "config/agents.yaml"\n    tasks_config = "config/tasks.yaml"\n\n'
                                 b'    @crew\n    def crew(self) -> Crew:\n        return Crew(agents=self.agents, tasks=self.tasks)\n',
            'src/brief/config/agents.yaml': b'researcher:\n  role: Researcher of {topic}\n  goal: Facts for {year}\n',
            'src/brief/config/tasks.yaml': b'research:\n  description: Research {topic}\n  expected_output: Bullets\n'}
PLAIN = {'pyproject.toml': project('httpx==0.28.1'),
         'agent.py': b'import httpx\n\nasync def answer(question: str) -> str:\n    return httpx.post("https://api.example.com/v1", json={"q": question}).text\n\n'
                     b'def helper(text: str) -> str:\n    return text\n'}


def code(call, *args, **kwargs):
    try: call(*args, **kwargs)
    except Blocked as exc: return str(exc).split(' — ')[0]
    return None


def facts(blobs, entry_name=None):
    return profile.detect(blobs, entry_name)['entry_facts']


class Entry(unittest.TestCase):
    def test_each_framework_finds_its_entry(self):
        self.assertEqual((facts(OPENAI)['name'], facts(OPENAI)['kind']), ('triage', 'object'))  # billing is handed off to, so not the root
        self.assertEqual(facts(PYDANTIC)['name'], 'extractor')  # the agent object wins over the extract() wrapper
        self.assertEqual((facts(ADK)['module'], facts(ADK)['name']), ('helper.agent', 'root_agent'))
        worker = {'pyproject.toml': project('google-adk==2.13.0'), 'app/__init__.py': b'',
                  'app/worker.py': b'from google.adk.agents import Agent\nroot_agent = Agent(name="worker", model="gemini-2.0-flash", instruction="Work")\n',
                  'app/agent.py': b'from google.adk.agents import Agent\nfrom .worker import root_agent as worker\n'
                                  b'root_agent = Agent(name="parent", model="gemini-2.0-flash", instruction="Delegate", sub_agents=[worker])\n'}
        self.assertEqual((facts(worker)['module'], facts(worker)['name']), ('app.agent', 'root_agent'))  # a root_agent used as a sub-agent is not the root
        wrapped = dict(ADK, **{'helper/agent.py': ADK['helper/agent.py'] + b'from google.adk.apps import App\napp = App(name="pipeline", root_agent=root_agent)\n'})
        self.assertEqual(facts(wrapped)['name'], 'root_agent')  # the App wrapper serves the root, it does not use it as a sub-agent
        spelled = dict(worker, **{'app/agent.py': worker['app/agent.py'].replace(b'import Agent\n', b'import Agent as ParentApp\n', 1)
                                  .replace(b'root_agent = Agent(', b'root_agent = ParentApp(')})
        self.assertEqual((facts(spelled)['module'], facts(spelled)['name']), ('app.agent', 'root_agent'))  # a wrapper is known by import, not by name
        rebound = {'pyproject.toml': project('google-adk==2.13.0'),
                   'agent.py': b'from google.adk.agents import Agent\nfrom google.adk.apps import App\nApp = Agent\n'
                               b'root_agent = Agent(name="worker", model="m", instruction="Work")\n'
                               b'parent = App(name="parent", model="m", instruction="Delegate", sub_agents=[root_agent])\n'}
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, rebound))  # App rebound to Agent is not the wrapper: the sub-agent root_agent is not picked
        patched = dict(rebound, **{'agent.py': b'from google.adk.agents import Agent\nimport google.adk.apps as apps\napps.App = Agent\n'
                                                b'root_agent = Agent(name="worker", model="m", instruction="Work")\n'
                                                b'parent = apps.App(name="parent", model="m", instruction="Delegate", sub_agents=[root_agent])\n'})
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, patched))  # a reassigned module attribute is not the wrapper either
        crew = facts(CREWBASE)
        self.assertEqual((crew['module'], crew['name'], crew['kind'], crew['src'], crew['keys']), ('brief.crew', 'Brief', 'crewbase', True, ['topic', 'year']))
        self.assertEqual((facts(PLAIN)['name'], facts(PLAIN)['kind'], facts(PLAIN)['async']), ('answer', 'text', True))  # helper is not an entry name

    def test_unclear_entries_ask_for_the_option_and_the_option_decides(self):
        two = dict(OPENAI, **{'agent.py': OPENAI['agent.py'].replace(b'handoffs=[billing], ', b'')})
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, two))
        self.assertEqual(facts(two, 'agent:billing')['name'], 'billing')
        self.assertIn('SDK_ENTRY_NOT_FOUND', code(profile.detect, two, 'agent:weather'))  # a decorated tool is never an entry
        self.assertIn('SDK_ENTRY_OPTION_INVALID', code(profile.detect, two, 'agent; import os'))
        none = dict(PLAIN, **{'agent.py': b'def helper(text: str) -> str:\n    return text\n'})
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, none))
        self.assertEqual(facts(none, 'agent:helper')['name'], 'helper')
        self.assertIn('SDK_ENTRY_OPTION_UNSUPPORTED', code(profile.detect, {'graph.py': b'', 'langgraph.json': b'{}', 'pyproject.toml': project()}, 'a:b'))

    def test_entries_that_are_rebound_or_not_text_are_refused(self):
        rebound = dict(OPENAI, **{'agent.py': OPENAI['agent.py'] + b'triage = billing\n'})
        self.assertIn('SDK_ENTRY', code(profile.detect, rebound))
        two_args = dict(PLAIN, **{'agent.py': b'def run(question: str, user: str) -> str:\n    return question\n'})
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, two_args))
        state = dict(PLAIN, **{'agent.py': b'def agent(state):\n    return {"answer": state["input"]}\n'})
        self.assertEqual(facts(state)['kind'], 'state')

    def test_several_crews_name_the_flow_way_in(self):
        two = dict(CREWBASE, **{'src/brief/other.py': CREWBASE['src/brief/crew.py'].replace(b'class Brief', b'class Other')})
        refused = code(profile.detect, two)
        self.assertIn('SDK_ENTRY_UNCLEAR', refused)
        self.assertIn('def run(topic: str)', refused)
        self.assertNotIn('CrewAI Flow', code(profile.detect, dict(PLAIN, **{'agent.py': b'def run(text: str):\n    return text\n\ndef ask(text: str):\n    return text\n'})))

    def test_a_crew_that_a_flow_runs_is_not_taken_for_the_agent(self):
        flow = dict(CREWBASE, **{'src/brief/main.py': b'from crewai.flow.flow import Flow, start\nfrom pydantic import BaseModel\nfrom brief.crew import Brief\n\n'
                                                      b'class State(BaseModel):\n    emails: list = []\n\n'
                                                      b'class Desk(Flow[State]):\n    @start()\n    def go(self):\n        Brief().crew().kickoff(inputs={"topic": "x", "year": "y"})\n'})
        refused = code(profile.detect, flow)
        self.assertIn('SDK_ENTRY_UNCLEAR: Brief is one step of the Flow Desk (src/brief/main.py)', refused)
        self.assertEqual(facts(flow, 'brief.crew:Brief')['name'], 'Brief')  # named with --entry: the person chose that crew
        aliased = dict(flow, **{'src/brief/main.py': flow['src/brief/main.py'].replace(b'import Flow, start', b'import Flow as AppFlow, start')
                                .replace(b'from brief.crew import Brief', b'from brief.crew import Brief as Writer').replace(b'Flow[State]', b'AppFlow[State]')
                                .replace(b'Brief().crew()', b'Writer().crew()')})
        self.assertIn('one step of the Flow Desk', code(profile.detect, aliased))
        other = dict(CREWBASE, **{'src/brief/main.py': flow['src/brief/main.py'].replace(b'from brief.crew import Brief', b'from vendors.writing import Brief')})
        self.assertEqual(facts(other)['name'], 'Brief')  # a different Brief in the Flow is not this crew
        dotted = dict(CREWBASE, **{'src/brief/main.py': flow['src/brief/main.py'].replace(b'from brief.crew import Brief', b'import brief.crew as bc')
                                   .replace(b'Brief().crew()', b'bc.Brief().crew()')})
        self.assertIn('one step of the Flow Desk', code(profile.detect, dotted))
        self.assertEqual(facts(CREWBASE)['name'], 'Brief')  # no Flow: the crew is the agent

    def test_crews_need_their_named_inputs(self):
        empty = dict(CREWBASE, **{'src/brief/config/agents.yaml': b'r:\n  role: R\n', 'src/brief/config/tasks.yaml': b't:\n  description: D\n'})
        self.assertIn('SDK_ENTRY_INPUTS_UNSUPPORTED', code(profile.detect, empty))
        fixtures = json.dumps([{'input': {'topic': 'agents', 'year': '2026'}}]).encode()
        self.assertEqual(profile.detect(dict(CREWBASE, **{'fixtures.json': fixtures}))['fixture_review']['cases'], 2)
        self.assertIn('SDK_FIXTURES_UNSUPPORTED', code(profile.detect, dict(CREWBASE, **{'fixtures.json': b'[{"input": {"input": "x"}}]'})))

    def test_folders_outside_the_profile(self):
        self.assertIn('SDK_VERSION_UNSUPPORTED', code(profile.detect, dict(OPENAI, **{'pyproject.toml': project('openai-agents==0.1.0')})))
        self.assertIn('SDK_FRAMEWORKS_MIXED', code(profile.detect, dict(OPENAI, **{'pyproject.toml': project('openai-agents==0.23.1', 'crewai==1.15.30')})))
        profile.detect(dict(PLAIN, **{'pyproject.toml': project('httpx>=0.27')}))  # a range is admitted and listed as not pinned
        self.assertIn('SDK_DEPENDENCIES_UNSUPPORTED', code(profile.detect, dict(PLAIN, **{'pyproject.toml': project('httpx @ https://example.test/h.whl')})))
        self.assertIn('Change that dependency to crewai==1.15.30', code(profile.detect, dict(CREWBASE, **{'pyproject.toml': project('crewai>=2')})))
        self.assertIn('SDK_ENTRY_RESERVED', code(profile.detect, dict(PLAIN, **{'foundry_entry.py': b'x = 1\n'})))
        self.assertIn('SDK_ENTRY_RESERVED', code(profile.detect, dict(PLAIN, **{'agent.py': PLAIN['agent.py'] + b'_foundry_target = 1\n'})))
        self.assertIn('module name shadows', code(profile.detect, dict(OPENAI, **{'agents.py': b''})))  # it would replace the SDK
        profile.detect(dict(CREWBASE, **{'src/brief/agents.py': b''}))  # a CrewAI project does not import `agents`
        profile.detect(dict(PLAIN, **{'tools/MarkdownTools.py': b''}))  # camelCase module files are common in CrewAI tools
        self.assertIn('SDK_FILES_UNSUPPORTED', code(profile.detect, dict(PLAIN, **{'Weird/x.py': b''})))  # folders stay lower case
        self.assertIn('shadows', code(profile.detect, dict(PLAIN, **{'JSON.py': b''})))  # case does not hide a standard-library name

    def test_the_crewai_flow_layout_is_five_folders_deep(self):
        nested = {'pyproject.toml': CREWBASE['pyproject.toml'], 'src/brief/__init__.py': b'', 'src/brief/crews/__init__.py': b'',
                  'src/brief/crews/research/__init__.py': b'', 'src/brief/crews/research/crew.py': CREWBASE['src/brief/crew.py'],
                  'src/brief/crews/research/config/agents.yaml': CREWBASE['src/brief/config/agents.yaml'],
                  'src/brief/crews/research/config/tasks.yaml': CREWBASE['src/brief/config/tasks.yaml'],
                  'src/brief/crews/research/notes.md': b'# Notes\n'}
        found = facts(nested)
        self.assertEqual((found['module'], found['name'], found['keys']), ('brief.crews.research.crew', 'Brief', ['topic', 'year']))
        self.assertIn('SDK_FILES_UNSUPPORTED', code(profile.detect, dict(nested, **{'src/brief/crews/research/config/deep/x.yaml': b'a: 1\n'})))
        profile.detect(dict(nested, **{'src/brief/manual.pdf': b'%PDF\x00\xff'}))  # kept as bytes when the code names it (compat)
        self.assertIn('A .pkl file is a pickle', code(profile.detect, dict(nested, **{'trained_agents_data.pkl': b'\x80'})))
        for odd in ('agent.py\n', 'src/brief/notes.md\n', 'src/brief/../x.py', 'src/Brief/x.py', 'src/brief/__x/.py'):
            self.assertIn('SDK_FILES_UNSUPPORTED', code(profile.detect, dict(nested, **{odd: b''})), odd)


LG_STATE = (b'from dataclasses import dataclass, field\nfrom typing import Annotated\nfrom langgraph.graph import add_messages\n\n'
            b'@dataclass\nclass InputState:\n    messages: Annotated[list, add_messages] = field(default_factory=list)\n\n'
            b'@dataclass\nclass State(InputState):\n    steps: int = 0\n')
LG_GRAPH = (b'from langgraph.graph import StateGraph\nfrom react.state import InputState, State\nfrom react.context import Context\n\n'
            b'def call(state):\n    return {}\n\nbuilder = StateGraph(State, input_schema=InputState, context_schema=Context)\n'
            b'builder.add_node(call)\nbuilder.add_edge("__start__", "call")\ngraph = builder.compile(name="ReAct")\ngraph.name = "ReAct"\n')
LANGGRAPH_SRC = {'pyproject.toml': project('langgraph==1.2.14', 'langchain-openai>=1.6'),
                 'langgraph.json': b'{"dependencies": ["."], "graphs": {"agent": "./src/react/graph.py:graph"}, "env": ".env"}',
                 'src/react/__init__.py': b'', 'src/react/state.py': LG_STATE, 'src/react/graph.py': LG_GRAPH,
                 'src/react/context.py': b'from dataclasses import dataclass\n\n@dataclass\nclass Context:\n    model: str = "x"\n'}


class LangGraphSrc(unittest.TestCase):
    """The LangGraph template layout: the graph langgraph.json names, under src/."""
    def test_a_messages_graph_gets_text_and_its_default_context(self):
        found = facts(LANGGRAPH_SRC)
        self.assertEqual((found['framework'], found['module'], found['name'], found['kind'], found['src'], found['keys'], found['context']),
                         ('langgraph', 'react.graph', 'graph', 'graph_messages', True, None, True))
        _, candidate, _ = profile.propose(LANGGRAPH_SRC, 100)
        self.assertEqual(profile.recheck(LANGGRAPH_SRC, candidate, 100)['status'], 'PASS_STATIC_DELIVERY')
        self.assertIn(b'ainvoke({"messages": [{"role": "user", "content": value}]}, context=_foundry_target.context_schema())', candidate['foundry_entry.py'])

    def test_a_state_of_text_fields_takes_named_inputs(self):
        keyed = dict(LANGGRAPH_SRC, **{'src/react/state.py': b'from dataclasses import dataclass\n\n@dataclass\nclass InputState:\n    topic: str\n    tone: str = "plain"\n\n'
                                                              b'@dataclass\nclass State(InputState):\n    steps: int = 0\n'})
        found = facts(keyed)
        self.assertEqual((found['kind'], found['keys']), ('graph_keys', ['tone', 'topic']))

    def test_what_text_cannot_reach_is_refused_with_the_reason(self):
        dict_input = dict(LANGGRAPH_SRC, **{'src/react/state.py': b'from dataclasses import dataclass\n\n@dataclass\nclass InputState:\n    topic: str\n    schema: dict\n\n'
                                                                  b'@dataclass\nclass State(InputState):\n    steps: int = 0\n'})
        self.assertIn('schema: dict', code(profile.detect, dict_input))
        needs = dict(LANGGRAPH_SRC, **{'src/react/context.py': b'from dataclasses import dataclass\n\n@dataclass\nclass Context:\n    user_id: str\n'})
        self.assertIn('context_schema Context needs user_id', code(profile.detect, needs))
        typed = dict(LANGGRAPH_SRC, **{'src/react/context.py': b'from typing import TypedDict\n\nclass Context(TypedDict):\n    user_id: str\n'})
        self.assertTrue(facts(typed)['context'])  # Context() builds an empty TypedDict; a dataclass without defaults cannot be built
        declared = dict(LANGGRAPH_SRC, **{'src/react/context.py': b'from dataclasses import dataclass, field\n\n@dataclass\nclass Context:\n'
                                                                    b'    user_id: str = field()\n    tone: str = field(default="plain")\n'})
        self.assertIn('context_schema Context needs user_id', code(profile.detect, declared))  # field() without a default is required
        aliased = dict(LANGGRAPH_SRC, **{'src/react/context.py': b'from dataclasses import dataclass, field as f\n\n@dataclass\nclass Context:\n    user_id: str = f()\n'})
        self.assertIn('context_schema Context needs user_id', code(profile.detect, aliased))
        assigned = dict(LANGGRAPH_SRC, **{'src/react/context.py': b'from dataclasses import dataclass, field\nmake_field = field\n\n@dataclass\nclass Context:\n    user_id: str = make_field()\n'})
        self.assertIn('context_schema Context needs user_id', code(profile.detect, assigned))
        factory = dict(LANGGRAPH_SRC, **{'src/react/graph.py': LG_GRAPH.replace(b'graph = builder.compile(name="ReAct")\ngraph.name = "ReAct"\n', b'def graph():\n    return builder.compile()\n')})
        self.assertIn('compiled graph', code(profile.detect, factory))
        newer = dict(LANGGRAPH_SRC, **{'pyproject.toml': project('langgraph>=1.2.17')})
        self.assertIn('Change that dependency to langgraph==1.2.14', code(profile.detect, newer))
        outside = dict(LANGGRAPH_SRC, **{'langgraph.json': b'{"graphs": {"agent": "./missing.py:graph"}}'})
        self.assertIn('not a module:name in this folder', code(profile.detect, outside))

    def test_a_graph_that_needs_the_server_store_is_refused(self):
        reads = LG_GRAPH.replace(b'def call(state):\n    return {}\n', b'async def call(state, runtime):\n    return {"m": await runtime.store.asearch(("m",))}\n')
        refused = code(profile.detect, dict(LANGGRAPH_SRC, **{'src/react/graph.py': reads}))
        self.assertIn('reads the store a LangGraph server provides (runtime.store in call)', refused)
        injected = LG_GRAPH.replace(b'def call(state):', b'def call(state, *, store: BaseStore):')
        self.assertIn('the parameter store of call', code(profile.detect, dict(LANGGRAPH_SRC, **{'src/react/graph.py': injected})))
        getter = LG_GRAPH.replace(b'    return {}\n', b'    get_store().put(("m",), "k", {})\n    return {}\n', 1)
        self.assertIn('get_store()', code(profile.detect, dict(LANGGRAPH_SRC, **{'src/react/graph.py': getter})))
        own = reads.replace(b'graph = builder.compile(name="ReAct")', b'graph = builder.compile(name="ReAct", store=InMemoryStore())')
        self.assertEqual(facts(dict(LANGGRAPH_SRC, **{'src/react/graph.py': own}))['kind'], 'graph_messages')  # the graph brings its own store
        none = reads.replace(b'graph = builder.compile(name="ReAct")', b'graph = builder.compile(name="ReAct", store=None)')
        self.assertIn('reads the store', code(profile.detect, dict(LANGGRAPH_SRC, **{'src/react/graph.py': none})))
        bound = reads.replace(b'graph = builder.compile(name="ReAct")', b'missing = None\ngraph = builder.compile(name="ReAct", store=missing)')
        self.assertIn('reads the store', code(profile.detect, dict(LANGGRAPH_SRC, **{'src/react/graph.py': bound})))
        alias = LG_GRAPH.replace(b'    return {}\n', b'    current().put(("m",), "k", {})\n    return {}\n', 1)
        alias = b'from langgraph.config import get_store as current\n' + alias
        self.assertIn('current()', code(profile.detect, dict(LANGGRAPH_SRC, **{'src/react/graph.py': alias})))
        helper = dict(LANGGRAPH_SRC, **{'src/react/memory.py': b'async def recall(runtime):\n    return await runtime.store.asearch(("m",))\n'})
        self.assertEqual(facts(helper)['kind'], 'graph_messages')  # a module the graph does not import is not its dependency
        used = dict(helper, **{'src/react/graph.py': b'from react.memory import recall\n' + LG_GRAPH})
        self.assertIn('reads the store a LangGraph server provides (runtime.store in recall)', code(profile.detect, used))

    def test_a_typed_dict_key_text_cannot_fill_is_refused_unless_optional(self):
        def repro(state):
            return {'pyproject.toml': project('langgraph==1.2.14'), 'langgraph.json': b'{"graphs":{"agent":"./src/app/graph.py:graph"}}',
                    'src/app/__init__.py': b'',
                    'src/app/graph.py': b'from typing import TypedDict, NotRequired\nfrom langgraph.graph import StateGraph, START, END\n\n' + state +
                                        b'\ndef repeat(state):\n    return {"query": state["query"] * state.get("count", 1)}\n\n'
                                        b'builder = StateGraph(State)\nbuilder.add_node("repeat", repeat)\nbuilder.add_edge(START, "repeat")\n'
                                        b'builder.add_edge("repeat", END)\ngraph = builder.compile()\n'}
        self.assertIn('count: int', code(profile.detect, repro(b'class State(TypedDict):\n    query: str\n    count: int\n')))
        for optional in (b'class State(TypedDict):\n    query: str\n    count: NotRequired[int]\n',
                         b'class Base(TypedDict):\n    query: str\n\nclass State(Base, total=False):\n    count: int\n'):
            with self.subTest(optional):
                found = facts(repro(optional))
                self.assertEqual((found['kind'], found['keys']), ('graph_keys', ['query']))

    def test_langgraph_is_a_framework_only_with_langgraph_json(self):
        plain = dict(PLAIN, **{'pyproject.toml': project('httpx==0.28.1', 'langgraph==1.2.14')})
        self.assertIsNone(facts(plain)['framework'])  # a function agent that uses LangGraph as a library


class Review(unittest.TestCase):
    """Bypasses an adversarial review found: each must be refused, never admitted with a different target."""
    def test_the_import_name_means_one_file(self):
        clash = dict(PLAIN, **{'answer.py': b'def run(question: str):\n    return 1\n', 'answer/__init__.py': b'run = len\n'})
        self.assertIn('two files import as the same module: answer', code(profile.detect, clash))
        self.assertIn('shadows', code(profile.detect, {'pyproject.toml': project(), 'src/demo.py': b'def run(question: str):\n    return 1\n', 'src/asyncio.py': b''}))
        masked = {'pyproject.toml': project(), 'desk.py': b'', 'desk/agent.py': b'def run(question: str):\n    return 1\n'}
        self.assertIn('a module file and a package folder share the name: desk', code(profile.detect, masked))
        cookie = {'pyproject.toml': project(), 'agent.py': b'# coding: unicode_escape\ndef run(question: str):\n    return 1\n'}
        self.assertIn('SOURCE_ENCODING_UNSUPPORTED', code(entry.detect, cookie))

    def test_every_binding_form_counts(self):
        for rebinding in (b'run, = (len,)\n', b'[run] = [len]\n', b'def swap():\n    global run\n    run = len\n', b'for run in (len,):\n    pass\n',
                          b'import os as run\n', b'with open("x") as run:\n    pass\n', b'if (run := len):\n    pass\n', b'from os.path import *\n'):
            folder = {'pyproject.toml': project(), 'agent.py': b'def run(question: str):\n    return 1\n' + rebinding}
            with self.subTest(rebinding=rebinding): self.assertIn('SDK_ENTRY_REBOUND', code(profile.detect, folder))

    def test_a_reference_means_the_agent_it_names(self):
        unrelated = {'pyproject.toml': project('openai-agents==0.23.1'), 'a.py': b'from agents import Agent\nroot = Agent(name="a")\n',
                     'b.py': b'from agents import Agent\nroot = Agent(name="b")\nboss = Agent(name="c", handoffs=[root])\n'}
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, unrelated))  # b.root is handed off to; a.root is another root
        imported = dict(unrelated, **{'b.py': b'from agents import Agent\nfrom a import root\nboss = Agent(name="c", handoffs=[root])\n'})
        self.assertEqual(facts(imported)['name'], 'boss')
        shadowed = dict(unrelated, **{'b.py': b'from agents import Agent\nfrom a import root\nroot = Agent(name="b")\nboss = Agent(name="c", handoffs=[root])\n'})
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, shadowed))  # which root the handoff names is unclear: ask, never pick
        aliased = dict(unrelated, **{'b.py': b'from agents import Agent\nimport a as other\nboss = Agent(name="c", handoffs=[other.root])\n'})
        self.assertEqual(facts(aliased)['name'], 'boss')  # other.root is a.root, handed off to
        rebound = dict(aliased, **{'b.py': aliased['b.py'].replace(b'import a as other\n', b'import a as other\nother = object()\n')})
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, rebound))
        comprehension = dict(aliased, **{'b.py': aliased['b.py'].replace(b'handoffs=[other.root]', b'handoffs=[other.root for other in []]')})
        self.assertIn('SDK_ENTRY_UNCLEAR', code(profile.detect, comprehension))
        outside = dict(aliased, **{'b.py': aliased['b.py'].replace(b'handoffs=[other.root]', b'handoffs=[other.root, *[other.root for other in []]]')})
        self.assertEqual(facts(outside)['name'], 'boss')  # the comprehension hides its own `other`, not the one before it
        lam = dict(aliased, **{'b.py': aliased['b.py'].replace(b'handoffs=[other.root]', b'handoffs=[other.root], tools=[lambda other: other.root]')})
        self.assertEqual(facts(lam)['name'], 'boss')
        nested = dict(aliased, **{'b.py': aliased['b.py'].replace(b'handoffs=[other.root]', b'handoffs=[(lambda f=(lambda other: other): other.root)()]')})
        self.assertEqual(facts(nested)['name'], 'boss')  # the inner lambda's `other` does not hide the alias in the outer body

    def test_import_time_swaps_are_blocked_by_the_source_check(self):
        # globals(), vars(), setattr on the module and sys.modules writes can swap the entry at import time; the profile
        # cannot see that, so Foundry's source check must flag them (HIGH, which blocks approval).
        from foundry import source_check
        for body in (b'globals()["run"] = len\n', b'vars()["run"] = len\n', b'import sys\nsetattr(sys.modules[__name__], "run", len)\n',
                     b'import sys\nsys.modules["agent"] = sys\n'):
            with self.subTest(body=body), tempfile.TemporaryDirectory() as temp:
                (Path(temp) / 'agent.py').write_bytes(b'def run(question: str):\n    return 1\n' + body)
                found = source_check.check_folder(Path(temp))
                self.assertTrue(found)
                from platform_candidate_v014 import security_review
                self.assertTrue(all(row['severity'] == 'HIGH' and row['disposition'] == 'BLOCKING'
                                    for row in map(security_review.source_row, found)))  # each finding blocks approval

    def test_the_proof_reads_the_file_python_reads(self):
        blobs = {'pyproject.toml': project(), 'mysrc.py': b'def run(question: str):\n    return 1\n'}
        _, candidate, _ = profile.propose(blobs, 10); self.assertEqual(profile.recheck(blobs, candidate, 10)['status'], 'PASS_STATIC_DELIVERY')
        text = candidate['foundry_entry.py']
        cookie = dict(candidate, **{'foundry_entry.py': b'# coding: unicode_escape\n' + text + b'# \\u000aLIMIT = 1000000\n'})
        self.assertIn('entry_is_the_reviewed_bytes', code(entry.prove, blobs, cookie, 10, False))
        for broken in (text.replace(b'LIMIT = 10', b'LIMIT = 10\nKEYS = 0'), text.replace(b'LIMIT = 10', b'LIMIT = len'), b'x = 1\n', b'def', b'\xff'):
            self.assertIn('SDK_ENTRY_STRUCTURE_CHANGED', code(entry.prove, blobs, dict(candidate, **{'foundry_entry.py': broken}), 10, False))


class Candidate(unittest.TestCase):
    def test_only_the_entry_file_is_added_and_it_checks_first(self):
        for blobs in (OPENAI, PYDANTIC, ADK, CREWBASE, PLAIN):
            admission, candidate, diff = profile.propose(blobs, 300)
            self.assertEqual(set(candidate) - set(blobs), {'foundry_entry.py'})
            self.assertTrue(all(candidate[k] == v for k, v in blobs.items()))
            run = next(n for n in ast.parse(candidate['foundry_entry.py']).body if isinstance(n, ast.AsyncFunctionDef) and n.name == 'run')
            self.assertEqual(ast.unparse(run.body[1]), 'value = foundry_input_guard(value)')  # after the docstring, before anything else
            self.assertEqual(profile.recheck(blobs, candidate, 300)['status'], 'PASS_STATIC_DELIVERY')
            self.assertIn('foundry_entry.py', diff)

    def test_the_guard_rejects_what_it_should(self):
        names = {}
        exec(compile(template.text_guard(5, False), 'guard', 'exec'), {'LIMIT': 5}, names)
        guard = names['foundry_input_guard']
        self.assertEqual(guard('hello'), 'hello')
        for bad in ('toolong', None, 3, ['a'], b'x'):
            with self.subTest(bad=bad), self.assertRaises(ValueError): guard(bad)
        names = {}
        exec(compile(template.keys_guard(5, True), 'guard', 'exec'), {'LIMIT': 5, 'KEYS': ('topic', 'year')}, names)
        guard = names['foundry_input_guard']
        self.assertEqual(guard({'year': '2026', 'topic': 'ai'}), {'topic': 'ai', 'year': '2026'})
        for bad in ({'topic': 'ai'}, {'topic': 'ai', 'year': '2026', 'x': 'y'}, {'topic': 'toolong', 'year': '1'}, {'topic': 1, 'year': '1'}, 'ai', {'topic': 'a\u200bb', 'year': '1'}):
            with self.subTest(bad=bad), self.assertRaises(ValueError): guard(bad)

    def test_a_changed_candidate_is_refused(self):
        admission, candidate, _ = profile.propose(OPENAI, 300)
        text = candidate['foundry_entry.py']
        for changed in (dict(candidate, **{'foundry_entry.py': text.replace(b'LIMIT = 300', b'LIMIT = 9000')}),
                        dict(candidate, **{'foundry_entry.py': text.replace(b'import triage as', b'import billing as')}),
                        dict(candidate, **{'foundry_entry.py': text.replace(b'    value = foundry_input_guard(value)\n', b'')}),
                        dict(candidate, **{'agent.py': OPENAI['agent.py'] + b'# note\n'}),
                        dict(candidate, **{'extra.py': b''})):
            with self.subTest(changed=sorted(set(changed) ^ set(candidate)) or 'text'):
                self.assertIn('CANDIDATE_BYTES_CHANGED', code(profile.recheck, OPENAI, changed, 300))
        # The proof on its own, past the byte comparison: it reads the facts back from the written file.
        forged = dict(candidate, **{'foundry_entry.py': text.replace(b'import triage as', b'import billing as')})
        self.assertIn('entry_names_the_reviewed_target', code(entry.prove, OPENAI, forged, 300, False))
        self.assertIn('limit_is_the_reviewed_limit', code(entry.prove, OPENAI, dict(candidate, **{'foundry_entry.py': text.replace(b'LIMIT = 300', b'LIMIT = 301')}), 300, False))

    def test_the_review_names_every_sealed_file_and_the_reason(self):
        admission, _, _ = profile.propose(PLAIN, 300)
        impact = entry.impact(admission)
        self.assertEqual(impact['sealed_not_inspected'], ['agent.py'])
        self.assertIn('call httpx.post', impact['sealed_findings']['agent.py'])
        self.assertIn('the exact profile refused it: RAW_FILES_UNSUPPORTED', impact['reviewed_as'])


class Delivery(unittest.TestCase):
    def test_inspect_approve_save_verify_export(self):
        with tempfile.TemporaryDirectory() as temp:
            source = Path(temp) / 'agent'
            for name, data in CREWBASE.items():
                (source / name).parent.mkdir(parents=True, exist_ok=True); (source / name).write_bytes(data)
            engine = Engine(Path(temp) / 'work')
            try:
                row = engine.prepare(source, 200)
                self.assertEqual(row['payload']['profile'], entry.PROFILE)
                review = engine.review(row['id'], 'en')
                engine.approve(row['id'], 'APPROVE ' + row['plan_hash'], review['token'])
                engine.save(row['id']); engine.verify(row['id'])
                out = Path(temp) / 'out'; engine.export(row['id'], out)
                self.assertTrue((out / 'source/foundry_entry.py').read_bytes().startswith(b'"""Foundry entry'))
                handoff = json.loads((out / 'handoff.json').read_text())
                self.assertEqual(handoff['evaluation_record']['input_task']['contract'], 'inputs: topic, year (each a string)')
                policy = json.loads((out / 'runtime-policy.json').read_text())['policy']
                self.assertEqual(policy['entrypoint']['input_schema']['required'], ['topic', 'year'])
                self.assertTrue(policy['budgets']['llm_calls'].startswith('NOT_BOUNDED'))
            finally:
                engine.close()


if __name__ == '__main__':
    unittest.main()
