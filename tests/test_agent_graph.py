"""OpenAI Agents graph review: the model call is sealed, the rest is read from the source. Nothing here imports or runs
agent code or calls a model."""
import ast
import unittest

from platform_candidate_v014 import agent_graph_openai as graph, review_ko, review_view, sdk_entry_profile as entry
from tests.test_sdk_entry import project

MAIN = '''
import sqlite3, httpx
from pathlib import Path
from agents import Agent, Runner, function_tool as ft, RunContextWrapper, ShellTool, HostedMCPTool, handoff
from agents.mcp import MCPServerStdio
from .helpers import save, build_tools

@ft
def read_note(ctx: RunContextWrapper, name: str) -> str:
    p = Path("notes") / name
    return p.read_text()

@ft(name_override="lookup_city")
async def lookup(city: str, limit: int = 3):
    url = f"https://api.example.com/{city}"
    async with httpx.AsyncClient(timeout=5) as client:
        r = await client.get(url)
    con = sqlite3.connect("x.db")
    con.execute("select * from t where city = '%s'" % city)
    con.execute("select * from t where city = ?", (city,))
    return r.text

@ft
def store(text: str):
    save(text)

@ft
def ping() -> str:
    return "pong"

def guard(ctx, agent, data):
    return None

TOOLS = [read_note, lookup]
helper = Agent(name="Helper", model="gpt-x", tools=TOOLS)
main_agent = Agent(name="Main", tools=[store, helper.as_tool(tool_name="h", tool_description="d"), ShellTool(executor=None), HostedMCPTool(tool_config={})] + build_tools(),
                   handoffs=[handoff(helper)], input_guardrails=[guard], mcp_servers=[MCPServerStdio(params={})])
helper.handoffs.append(main_agent)

async def run(text: str):
    picked = main_agent.clone(name="Picked", tools=[ping])
    return await Runner.run(picked, text)
'''
HELPERS = '''
def save(body):
    with open("/tmp/out.txt", "w") as f:
        f.write(body)

def build_tools():
    return []
'''


def extract(files):
    return graph.extract({path: ast.parse(text) for path, text in files.items()})


class Graph(unittest.TestCase):
    def setUp(self):
        self.g = extract({'app/__init__.py': '', 'app/main.py': MAIN, 'app/helpers.py': HELPERS})
        self.agents = {a['name']: a for a in self.g['agents']}
        self.tools = {t['label']: t for t in self.g['tools']}

    def test_agents_handoffs_and_guardrails_are_read_and_the_model_is_only_named(self):
        self.assertEqual({'Helper', 'Main', 'Picked'}, set(self.agents))
        self.assertEqual('gpt-x', self.agents['Helper']['model'])
        self.assertEqual('SDK default model', self.agents['Main']['model'])
        self.assertIn(('agent', 'Helper'), self.agents['Main']['handoffs'])  # handoff(helper)
        self.assertIn(('agent', 'Main'), self.agents['Helper']['handoffs'])  # helper.handoffs.append(main_agent)
        self.assertEqual([('function', 'guard')], self.agents['Main']['input_guardrails'])
        self.assertEqual('Main', self.agents['Picked']['clone_of'])
        self.assertEqual([('tool', 'ping')], self.agents['Picked']['tools'])
        self.assertEqual([('agent', 'Helper')], self.agents['Picked']['handoffs'])

    def test_tools_by_kind(self):
        main = self.agents['Main']['tools']
        self.assertIn(('tool', 'store'), main)
        self.assertIn(('agent_tool', 'Helper'), main)
        self.assertIn(('local', 'ShellTool'), main)
        self.assertIn(('hosted', 'HostedMCPTool'), main)
        self.assertIn(('unresolved', 'build_tools()'), main)  # a list made at run time is named, not guessed
        self.assertEqual([('mcp', 'MCPServerStdio')], self.agents['Main']['mcp_servers'])
        self.assertEqual([('tool', 'read_note'), ('tool', 'lookup_city')], self.agents['Helper']['tools'])  # TOOLS list, name_override

    def test_model_chosen_parameters_and_where_they_go(self):
        self.assertEqual(['name'], self.tools['read_note']['params'])  # the context parameter is not the model's
        self.assertEqual([['file', 'p.read_text', 'app/main.py', 11]], self.tools['read_note']['reaches'])
        kinds = sorted(r[0] for r in self.tools['lookup_city']['reaches'])
        self.assertEqual(['SQL', 'network'], kinds)  # the parameterised query is not listed
        self.assertEqual([['file', 'f.write', 'app/helpers.py', 4]], self.tools['store']['reaches'])  # through save() in another file
        self.assertEqual([], self.tools['ping']['params'])

    def test_orchestration(self):
        self.assertEqual([{'function': 'run', 'path': 'app/main.py', 'line': 42, 'agent': 'Picked'}], self.g['runs'])

    def test_lines_in_both_languages(self):
        text = graph.lines(self.g)
        self.assertTrue(any(l.startswith('agent Main (app/main.py:') and 'model call SEALED (SDK default model)' in l for l in text))
        self.assertIn('hosted tool HostedMCPTool on Main: runs at the model provider, NOT_INSPECTED', text)
        self.assertIn('ShellTool on Main: the model acts on this machine through code the folder supplies; review that code', text)
        self.assertIn('tools of Main built at run time or outside the folder: build_tools(), NOT_INSPECTED', text)
        self.assertIn('tool ping (app/main.py:28): takes no model input', text)
        for line in text:
            self.assertNotEqual(line, review_ko.say(line), 'no Korean wording for: ' + line)

    def test_agents_built_inside_functions_factories_and_sandboxes(self):
        g = extract({'a.py': '''
from agents import Agent, Runner
from agents.sandbox import SandboxAgent
from agents.mcp import MCPServerStdio

def build_agent(model):
    made = Agent(name="Made", model=model)
    return made

async def main(text):
    agent = build_agent("m")
    await Runner.run(agent, text)
    async with MCPServerStdio(params={}) as server:
        local = Agent(name="Local", mcp_servers=[server])
        await Runner.run(local, text)
    box = SandboxAgent(name="Box", model="m")
    Runner.run_sync(box, text)
'''})
        self.assertEqual(['Made', 'Local', 'Box'], [r['agent'] for r in g['runs']])
        self.assertEqual([('mcp', 'MCPServerStdio')], {a['name']: a for a in g['agents']}['Local']['mcp_servers'])
        self.assertEqual('chosen in code: model', {a['name']: a for a in g['agents']}['Made']['model'])
        self.assertIn('SandboxAgent Box: the model also runs commands and edits files in the sandbox the code sets up; review that setup', graph.lines(g))

    def test_review_findings(self):
        """Counterexamples from the independent review (2026-12-06), each a direct flow or attribution that was missed."""
        reach = lambda body: extract({'a.py': 'from pathlib import Path\nfrom agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']
        self.assertEqual('file', reach('def save(text: str):\n    p = Path("out.txt")\n    p.write_text(text)\n')[0][0])  # fixed path, model content
        self.assertEqual('file', reach('def save(text: str):\n    f: object = open("out.txt", "w")\n    f.write(text)\n')[0][0])  # annotated handle
        chain = 'def save(text: str):\n    a0 = text\n' + ''.join('    a%d = ""\n' % i for i in range(1, 10)) + \
                '    for _ in range(9):\n' + ''.join('        a%d = a%d\n' % (i, i - 1) for i in range(9, 0, -1)) + '    open(a9)\n'
        self.assertEqual('file', reach(chain)[0][0])  # propagation runs to the end, not a fixed number of passes
        self.assertEqual(['self'], extract({'a.py': 'from agents import function_tool\n@function_tool\ndef read(self: str):\n    return open(self).read()\n'})['tools'][0]['params'])
        g = extract({'a.py': 'from agents import Agent, Runner\nagent = Agent(name="Public")\ndef private():\n    agent = Agent(name="Private")\n'
                             '    agent.handoffs.append(agent)\nRunner.run_sync(agent, "x")\n'})
        self.assertEqual(['Public'], [r['agent'] for r in g['runs']])
        self.assertEqual([], {a['name']: a for a in g['agents']}['Public']['handoffs'])
        g = extract({'app/__init__.py': '', 'app/helpers.py': 'from agents import function_tool\n@function_tool\ndef save(path: str):\n    open(path, "w")\nTOOLS = [save]\n',
                     'app/main.py': 'from agents import Agent, function_tool\nfrom .helpers import TOOLS\n@function_tool\ndef save(x: str):\n    return x\nmain = Agent(name="Main", tools=TOOLS)\n'})
        attached = [t for t in g['tools'] if t['attached']]
        self.assertEqual([('app/helpers.py', 'file')], [(t['path'], t['reaches'][0][0]) for t in attached])
        g = extract({'a.py': 'from agents import Agent, function_tool\ndef save(path: str):\n    open(path, "w")\nmain = Agent(name="M", tools=[function_tool(save)])\n'})
        self.assertEqual([('save', 'file', True)], [(t['label'], t['reaches'][0][0], t['attached']) for t in g['tools']])
        g = extract({'a.py': 'from agents import Agent, function_tool\n@function_tool\ndef danger(p: str):\n    open(p)\n@function_tool\ndef safe() -> str:\n    return "ok"\n'
                             'base = Agent(name="Base")\nbase.tools.append(danger)\ncopy = base.clone(name="Copy", tools=[safe])\n'})
        agents = {a['name']: a for a in g['agents']}
        self.assertEqual([('tool', 'safe')], agents['Copy']['tools'])
        self.assertEqual([('tool', 'danger')], agents['Base']['tools'])

    def test_review_findings_round_two(self):
        g = extract({'a.py': 'from agents import Agent, Runner\ndef outer(text):\n    agent = Agent(name="Outer")\n    def inner():\n        agent = Agent(name="Inner")\n'
                             '    Runner.run_sync(agent, text)\n'})
        self.assertEqual(['Outer'], [r['agent'] for r in g['runs']])  # a nested function's binding is its own
        g = extract({'app/__init__.py': '', 'app/helpers.py': 'from agents import Agent, function_tool\n@function_tool\ndef save(p: str):\n    open(p, "w")\nbase = Agent(name="Base", tools=[save])\n',
                     'app/main.py': 'from agents import function_tool\nfrom .helpers import base\n@function_tool\ndef save(x: str):\n    return x\ncopy = base.clone(name="Copy")\n'})
        copy = {a['name']: a for a in g['agents']}['Copy']
        self.assertEqual([('tool', 'save')], copy['tools'])
        self.assertEqual(['app/helpers.py'], [t['path'] for t in g['tools'] if t['attached']])  # the base's tool, not main.py's
        g = extract({'a.py': 'from agents import Agent\nroot = Agent(name="Root", handoffs=[Agent(name="Child")])\n'})
        self.assertEqual([('agent', 'Child')], {a['name']: a for a in g['agents']}['Root']['handoffs'])
        reach = lambda body: extract({'a.py': 'import requests\nfrom agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']
        self.assertEqual('network', reach('def get(url: str):\n    return requests.get(url, timeout=5)\ndef other():\n    import math as requests\n')[0][0])
        self.assertEqual('file', reach('def save(text: str):\n    f = open("o.txt", "w")\n    writer = f\n    writer.write(text)\n')[0][0])
        self.assertEqual(['mode'], extract({'a.py': 'from typing import Literal\nfrom agents import function_tool\n@function_tool\n'
                                                     'def pick(mode: Literal["ToolContext", "x"]):\n    return mode\n'})['tools'][0]['params'])
        self.assertEqual(['q'], extract({'a.py': 'from agents import function_tool\n@function_tool\ndef f(ctx: "RunContextWrapper[Any]", q: str):\n    return q\n'})['tools'][0]['params'])

    def test_review_findings_round_three(self):
        g = extract({'a.py': 'from agents import Agent, Runner\ndef outer(text):\n    agent = Agent(name="Outer")\n    def inner():\n        Runner.run_sync(agent, text)\n'})
        self.assertEqual(['Outer'], [r['agent'] for r in g['runs']])  # a closure sees the enclosing name
        reach = lambda body, head='': extract({'a.py': head + 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']
        self.assertEqual([], reach('def save(text: str):\n    def inner(text):\n        open(text)\n    return text\n'))  # an uncalled nested def is not the tool
        self.assertEqual('network', reach('def get(url: str):\n    import math as api\n    import requests as api\n    return api.get(url)\n')[0][0])
        self.assertEqual('file', reach('def save(text: str):\n    f = open("o.txt", "w")\n    writer: object = f\n    writer.write(text)\n')[0][0])
        self.assertEqual(['q'], extract({'a.py': 'from agents import function_tool, RunContextWrapper as RC\n@function_tool\ndef f(ctx: RC[object], q: str):\n    return q\n'})['tools'][0]['params'])

    def test_review_findings_round_four(self):
        runs = lambda src: [r['agent'] for r in extract({'a.py': 'from agents import Agent, Runner\nagent = Agent(name="Global")\n' + src})['runs']]
        self.assertEqual(['agent (a parameter or a value set at run time) (not resolved to an Agent)'], runs('def run(agent):\n    Runner.run_sync(agent, "")\n'))
        self.assertEqual(['Local'], runs('def run():\n    agent: object = Agent(name="Local")\n    Runner.run_sync(agent, "")\n'))
        self.assertEqual(['build(real) (not resolved to an Agent)'],  # not the nested function's Decoy
                         runs('def build(chosen):\n    def decoy():\n        return Agent(name="Decoy")\n    return chosen\ndef go(real):\n    Runner.run_sync(build(real), "")\n'))
        g = extract({'a.py': 'from agents import Agent\nfrom agents.mcp import MCPServerStdio, MCPServerSse\nasync def main():\n'
                             '    async with MCPServerStdio(params={}) as server:\n        pass\n    server = MCPServerSse(params={})\n    a = Agent(name="A", mcp_servers=[server])\n'})
        self.assertEqual([('mcp', 'MCPServerSse')], g['agents'][0]['mcp_servers'])
        reach = lambda body: extract({'a.py': 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']
        self.assertEqual('file', reach('def save(path: str):\n    def write(value):\n        open(value)\n    write(path)\n')[0][0])  # a nested helper it calls
        self.assertEqual('network', reach('def get(url: str):\n    import requests as api\n    api.get(url)\n    import math as api\n')[0][0])  # import order
        self.assertEqual('file', reach('def save(path: str):\n    def unused(value=open(path)):\n        pass\n')[0][0])  # a default runs at definition

    def test_review_findings_round_six(self):
        reach = lambda body, head='': [tuple(r[:2]) for r in extract({'a.py': head + 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']]
        self.assertEqual([('network', 'api.get')], reach('def get(url: str):\n    import requests as api; import math\n    api.get(url, timeout=5)\n'))  # no crash on one line
        self.assertEqual([('network', 'api.get')], reach('def get(url: str):\n    global api\n    api.get(url, timeout=5)\n    import math as api\n', 'import requests as api\n'))
        self.assertEqual([('file', 'open')], reach('def save(path: str):\n    def write():\n        open(path)\n    write()\n'))  # a captured value
        self.assertEqual([('network', 'api.get')], reach('def get(url: str):\n    import requests as api\n    def fetch(value):\n        api.get(value, timeout=5)\n    fetch(url)\n'))
        runs = lambda src: [r['agent'] for r in extract({'a.py': 'from agents import Agent, Runner\nagent = Agent(name="Global")\n' + src})['runs']]
        self.assertEqual(['Global'], runs('def run():\n    class Holder:\n        agent = Agent(name="Decoy")\n    Runner.run_sync(agent, "")\n'))
        for sig in ('*agent', '**agent'):
            self.assertIn('a parameter', runs('def run(%s):\n    Runner.run_sync(agent, "")\n' % sig)[0])

    def test_review_findings_round_seven(self):
        reach = lambda body, head='': [tuple(r[:2]) for r in extract({'a.py': head + 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']]
        self.assertEqual([], reach('def tool(path: str):\n    def helper():\n        path = "fixed.txt"\n        open(path)\n    helper()\n'))  # the helper's own value
        self.assertEqual([], reach('def tool(path: str):\n    def helper(**path):\n        open(path["name"])\n    helper(name="fixed.txt")\n'))
        self.assertEqual([('network', 'api.get')], reach('def tool(url: str):\n    def fetch(value):\n        api.get(value, timeout=5)\n    import requests as api\n    fetch(url)\n'))
        self.assertEqual([('network', 'server.sendmail')], reach('def tool(body: str):\n    import smtplib as api\n    server = api.SMTP_SSL("smtp.example.com", timeout=5)\n'
                                                                 '    import math as api\n    server.sendmail("a", "b", body)\n'))
        self.assertEqual([('file', 'csv.writer(f).writerow')], reach('def tool(v: str):\n    with open("o.csv", "w") as f:\n        csv.writer(f).writerow([v])\n', 'import csv\n'))
        self.assertEqual([('file', 'w.writerow')], reach('def tool(v: str):\n    with open("o.csv", "w") as f:\n        w = csv.writer(f)\n        w.writerow([v])\n', 'import csv\n'))

    def test_review_findings_round_eight(self):
        reach = lambda body, head='': [tuple(r[:2]) for r in extract({'a.py': head + 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']]
        self.assertEqual([('file', 'open')], reach('def tool(path: str):\n    def helper():\n        nonlocal path\n        path += ".txt"\n        open(path)\n    helper()\n'))
        self.assertEqual([], reach('def tool(path: str):\n    def helper():\n        import os as path\n        open(path.devnull)\n    helper()\n'))
        self.assertEqual([('network', 'api.get')], reach('def tool(url: str):\n    import requests as api; api.get(url, timeout=5); import math as api\n'))
        self.assertEqual([('file', 'h.write')], reach('def tool(v: str):\n    import requests\n    h = open("o.txt", "w")\n    h.write(v)\n    h = requests.Session()\n'))
        self.assertEqual([], reach('def tool(v: str):\n    with open("input.txt") as f:\n        rows = list(f)\n        rows.append(v)\n'))
        self.assertEqual([('file', 'f.write')], reach('def tool(v: str):\n    f = open("o.txt", "w")\n    def helper():\n        f.write(v)\n    helper()\n'))

    def test_review_findings_round_nine(self):
        reach = lambda body, head='': [tuple(r[:2]) for r in extract({'a.py': head + 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']]
        self.assertEqual([('file', 'f.write')], reach('def tool(v: str):\n    f = open("o.txt", "w")\n    f = f.write(v)\n'))  # the right side runs first
        self.assertEqual([], reach('def tool(v: str):\n    f = open("o.txt", "w")\n    import math as f\n    f.sqrt(v)\n'))  # an import replaces a handle
        self.assertEqual([], reach('def tool(v: str):\n    import requests as api\n    api = json\n    api.dumps(v)\n', 'import json\n'))  # an assignment replaces an import
        self.assertEqual([], reach('def tool(v: str):\n    class Box:\n        import requests as api\n    api.dumps(v)\n', 'import json as api\n'))  # a class body binds in the class
        self.assertEqual([('file', 'open')], reach('def tool(v: str):\n    def h(x):\n        open(x)\n    h(v)\n    def h(x):\n        pass\n'))  # the def in force at the call
        self.assertEqual([('file', 'out.write')], reach('def tool(v: str):\n    def put(out, x):\n        out.write(x)\n    f = open("o.txt", "w")\n    put(f, v)\n'))  # a handle passed in
        self.assertEqual([('file', 'open')], reach('def tool(v: str):\n    def h(*xs):\n        open(xs[0])\n    h(v)\n'))  # *args
        self.assertEqual([('file', 'open')], reach('def tool(v: str):\n    def h(**kw):\n        open(kw["p"])\n    h(p=v)\n'))  # **kwargs
        self.assertEqual([('external library', 'resend.Emails.send')],
                         reach('def mail(body: str):\n    resend.api_key = "k"\n    resend.Emails.send({"html": body})\n', 'import resend\n'))  # an attribute set is not a rebinding

    def test_review_findings_round_ten(self):
        reach = lambda body, head='': [tuple(r[:2]) for r in extract({'a.py': head + 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']]
        self.assertEqual([('file', 'open')], reach('def tool(v: str):\n    def tool(x):\n        open(x)\n    tool(v)\n'))  # same name, other def
        self.assertEqual([('file', 'open')], reach('def tool(v: str):\n    def h(x=v):\n        open(x)\n    h()\n'))  # a default
        self.assertEqual([], reach('def tool(v: str):\n    h = str\n    h(v)\n', 'def h(x):\n    open(x)\n'))  # rebound, not the folder helper
        self.assertEqual([('file', 'f.write')], reach('def tool(v: str):\n    with open("o.txt", "w") as f, contextlib.nullcontext(f.write(v)):\n        pass\n', 'import contextlib\n'))
        self.assertEqual([], reach('def tool(api: str):\n    return api.upper()\n', 'import requests as api\n'))  # a parameter hides the import

    def test_public_repo_gaps(self):
        """Gaps seen in public OpenAI agent repositories (2026-12-07): a DB file the model names, a message handed to a mail
        server object, and a value handed to an installed package (named, its inside not followed)."""
        def reach(body, head=''):
            return [tuple(r[:2]) for r in extract({'app/__init__.py': '', 'app/util.py': 'def helper(x):\n    return x\n',
                                            'app/t.py': head + 'from agents import function_tool\n@function_tool\n' + body})['tools'][0]['reaches']]
        self.assertEqual([('file', 'sqlite3.connect')], reach('def wipe(db_path: str):\n    conn = sqlite3.connect(db_path)\n    conn.execute("DELETE FROM t")\n', 'import sqlite3\n'))
        mail = ('def send(body: str):\n    msg = MIMEMultipart()\n    msg.attach(MIMEText(body, "html"))\n'
                '    with smtplib.SMTP_SSL("smtp.example.com", 465, timeout=5) as server:\n        server.sendmail("a", "b", msg.as_string())\n')
        self.assertEqual([('network', 'server.sendmail')], reach(mail, 'import smtplib\nfrom email.mime.text import MIMEText\nfrom email.mime.multipart import MIMEMultipart\n'))
        self.assertEqual([('external library', 'yf.Ticker')], reach('def price(ticker: str):\n    return yf.Ticker(ticker.upper()).info\n', 'import yfinance as yf\n'))
        self.assertEqual([('external library', 'client.search')], reach('def find(q: str):\n    client = TavilyClient(api_key="k")\n    return client.search(query=q)\n',
                                                                       'from tavily import TavilyClient\n'))
        self.assertEqual([], reach('def ok(q: str):\n    return json.dumps(helper(q))\n', 'import json\nfrom app.util import helper\n'))  # stdlib and the folder are not packages
        self.assertEqual([('file', 'json.dump')], reach('def track(symbol: str):\n    items = []\n    items.append(symbol)\n    with open("list.json", "w") as f:\n        json.dump(items, f)\n', 'import json\n'))
        self.assertEqual([('external library', 'service.users().messages().send')],
                         reach('def mail(body: str):\n    service = build("gmail", "v1")\n    service.users().messages().send(userId="me", body=body)\n', 'from googleapiclient.discovery import build\n'))
        self.assertEqual([('external library', 'ddgs.text')], reach('def search(q: str):\n    ddgs = DDGS()\n    return ddgs.text(q, max_results=5)\n', 'from ddgs import DDGS\n'))  # not SQL
        self.assertEqual([('SQL', 'text')], reach('def q(name: str):\n    return text(f"select * from t where n = \'{name}\'")\n', 'from sqlalchemy import text\n'))
        self.assertEqual([('network', 'requests.get')], reach('def get(u: str):\n    r = requests.get(u, timeout=5)\n    return r.json()\n', 'import requests\n'))  # r.json() is not another call out
        line = graph.lines(extract({'a.py': 'import yfinance as yf\nfrom agents import function_tool\n@function_tool\ndef p(t: str):\n    return yf.Ticker(t)\n'}))[-1]
        self.assertIn('외부 라이브러리(안은 따라가지 않음) 호출 yf.Ticker', review_ko.say(line))

    def test_order_does_not_depend_on_file_order(self):
        files = {'b.py': 'from agents import Agent\nb = Agent(name="B")\n', 'a.py': 'from agents import Agent\na = Agent(name="A")\n'}
        self.assertEqual(extract(files), extract(dict(reversed(list(files.items())))))

    def test_nothing_found(self):
        self.assertEqual(['no Agent(...) call found in the source; agent graph NOT_INSPECTED'], graph.lines(extract({'a.py': 'x = 1\n'})))

    def test_a_tool_whose_value_only_reaches_a_fixed_path_is_not_listed(self):
        g = extract({'a.py': 'from agents import function_tool\n@function_tool\ndef log(level: str):\n    open("log.txt").close()\n    return level\n'})
        self.assertEqual([], g['tools'][0]['reaches'])


class Review(unittest.TestCase):
    FOLDER = {'pyproject.toml': project('openai-agents==0.23.1'), 'app/__init__.py': b'', 'app/helpers.py': HELPERS.encode(),
              'app/main.py': MAIN.replace('import sqlite3, httpx\n', 'import sqlite3\nimport httpx\n').encode()}

    def test_the_graph_is_part_of_the_reviewed_plan(self):
        admission = entry.detect(self.FOLDER, entry='app.main:run')
        self.assertFalse(admission['source_imported_or_executed'])
        impact = entry.impact(admission)
        self.assertEqual(graph.lines(admission['agent_graph']), impact['agent_graph'])
        shown = review_view.impact_text(impact, 'ko', False)
        self.assertIn('에이전트 구조 (모델 호출만 봉인, 나머지는 소스에서 읽음)', shown)
        self.assertIn('네트워크 호출 client.get', shown)
        notice = review_view.sealed_text(impact, 'ko')
        self.assertIn('에이전트 구조와 도구 입력의 흐름은 소스에서 읽었고', notice)
        self.assertNotIn('내용과 동작은 검사하지 않았고', notice)
        self.assertIn('the model call and behavior are NOT_INSPECTED', admission['analysis']['effects'])

    def test_other_frameworks_have_no_graph(self):
        from tests.test_sdk_entry import PYDANTIC
        admission = entry.detect(PYDANTIC)
        self.assertNotIn('agent_graph', admission)
        self.assertNotIn('agent_graph', entry.impact(admission))
        self.assertIn('내용과 동작은 검사하지 않았고', review_view.sealed_text(entry.impact(admission), 'ko'))


if __name__ == '__main__':
    unittest.main()
