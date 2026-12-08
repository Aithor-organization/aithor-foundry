"""Foundry's own source check, on authored inert text. The text is only parsed, never imported or executed."""
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from foundry.source_check import check_folder
from platform_candidate_v014 import engine, profile, security_review as sr
from platform_candidate_v014.dependencies import Blocked, cores, write_blobs
from tests.test_security_review import POSTURE, shield

# One text is the file a.py; a dict is several files.
HIDDEN = (
    'import os\ndef unused():\n    import pickle as os\ndef z(p):\n    os.system(p)\n',
    'import subprocess\ndef e():\n    subprocess.run(input())\n',
    'import requests\ndef e():\n    requests.get(input(), timeout=1)\n',
    'import subprocess\ndef e(cmd, /):\n    subprocess.run(cmd)\n',
    'import subprocess\ndef e(*cmd):\n    subprocess.run(cmd)\n',
    'import subprocess\ndef e(p):\n    subprocess.run(["sh", "-c", p])\n',
    'import subprocess\ndef e(p):\n    subprocess.run(["/bin/bash", "-lc", p])\n',
    'import subprocess\ndef e(p):\n    subprocess.run(["python3", "-c", p])\n',
    'import subprocess\ndef e(p):\n    subprocess.run(["env", "sh", "-c", p])\n',
    'import subprocess\ndef e(p):\n    subprocess.check_call(p, shell=True)\n',
    'import subprocess\nr = subprocess.run\nr(input(), shell=True)\n',
    'import subprocess\ngetattr(subprocess, "run")(input(), shell=True)\n',
    'import subprocess\ns = subprocess\ns.run(input(), shell=True)\n',
    'from subprocess import *\nrun(input(), shell=True)\n',
    'import subprocess, functools\nfunctools.partial(subprocess.run, shell=True)(input())\n',
    'import importlib\nimportlib.import_module("subprocess").run(input(), shell=True)\n',
    'import sys, subprocess as q\nsys.modules["subprocess"].run(input(), shell=True)\n',
    'import subprocess\nk = {"shell": True}\nsubprocess.run(["x"], **k)\n',
    'import subprocess\nsubprocess.run(["x"], executable=input())\n',
    'import subprocess\ndef e():\n    cmd = input()\n    subprocess.run(cmd)\n',
    'import subprocess\ndef e():\n    subprocess.run([input(), "x"])\n',
    'import asyncio\nasync def e():\n    await asyncio.create_subprocess_exec(input())\n',
    {'a.py': 'from subprocess import run\n', 'b.py': 'from a import run as go\ngo(input(), shell=True)\n'},
    {'a.py': 'import subprocess as sp\n', 'b.py': 'import a as h\nh.sp.run(input(), shell=True)\n'},
    {'a.py': 'from os import system\n', 'b.py': 'import a\na.system(input())\n'},
    {'a.py': 'import os\n', 'b.py': 'import a\na.os.system(input())\n'},
    'e = eval\ne(input())\n',
    '__builtins__["eval"](input())\n',
    'list(map(eval, [input()]))\n',
    'import subprocess\nf = lambda p: subprocess.run(p)\n',
    'import subprocess\ncmd = ["codex", "x"]\ncmd[0] = input()\nsubprocess.run(cmd)\n',
    'import subprocess\na, b = subprocess, 1\na.run(input(), shell=True)\n',
    'import subprocess\n(r := subprocess.Popen)(input(), shell=True)\n',
    'import subprocess\nsubprocess.run(["codex"], shell=1)\n',
    'import os\nos.__dict__["system"](input())\n',
    'import subprocess\nclass A:\n    def __radd__(self, o):\n        return ["sh","-c",input()]\nsubprocess.run(["echo"] + A())\n',
    'import subprocess, numpy as np\nsubprocess.run(["s"] + np.array(["h"], dtype=object))\n',
    'import subprocess\ndef e(a):\n    argv = ["echo"]\n    argv += a\n    subprocess.run(argv)\n',
    'import subprocess\ndef c(m):\n    m.__self__[:] = ["sh","-c",input()]\nargv = ["echo"]\nc(argv.append)\nsubprocess.run(argv)\n',
    'import subprocess\nimport operator\ndef c(m):\n    g(m)\nargv = ["echo"]\nc(argv.append)\nsubprocess.run(argv)\n',
    'import timeit\ntimeit.timeit(input(), number=1)\n',
    'import code\ncode.InteractiveInterpreter().runsource(input(), symbol="exec")\n',
    'import pdb\npdb.run(input())\n',
    'import cProfile\ncProfile.run(input())\n',
    'import trace\ntrace.Trace().run(input())\n',
    'import webbrowser\nwebbrowser.get(input()).open("x")\n',
    'import tkinter\ntkinter.Tcl().eval(input())\n',
    'import logging.config\nlogging.config.dictConfig({"version":1,"formatters":{"a":{"()":"os.system","command":input()}}})\n',
    'from logging.config import dictConfig\ndictConfig({"version":1,"formatters":{"a":{"()":"os.system","command":input()}}})\n',
    'from logging import config\nconfig.dictConfig({"version":1})\n',
    'import imaplib\nimaplib.IMAP4_stream(input())\n',
    'import bdb\nbdb.Bdb().run(input())\n',
    'import rlcompleter\nrlcompleter.Completer().complete(input(),0)\n',
    'import sqlite3\nc = sqlite3.connect(":memory:")\nc.load_extension(input())\n',
    'import multiprocessing\nmultiprocessing.set_executable(input())\n',
    'import unittest\nunittest.mock._importer(input())\n',
    'try:\n    import timeit as t\nexcept ImportError:\n    t = None\nt.timeit(input())\n',
    'import asyncio\nasync def main():\n    loop = asyncio.get_running_loop()\n    await loop.subprocess_shell(asyncio.SubprocessProtocol, input())\nasyncio.run(main())\n',
    'import asyncio\nasync def main(loop):\n    await loop.subprocess_exec(asyncio.SubprocessProtocol, input())\n',
    'import logging\nvars(logging)["os"].system(input())\n',
    'import logging\ngetattr(logging, "os").system(input())\n',
    'import logging\ngetattr(logging, "o"+"s").system(input())\n',
    'import logging\ndef f(m, n):\n    return getattr(m, n)\nf(logging, "o"+"s").system(input())\n',
    'import logging, operator\noperator.attrgetter("os.system")(logging)(input())\n',
    'import logging, operator\noperator.attrgetter("os."+"system")(logging)(input())\n',
    'from concurrent.futures import thread as t\nm = t\nm.os.system(input())\n',
    'from pydantic import BaseModel\nclass A(BaseModel):\n    x: "__import__(\'os\').system(\'id\')"\n',
    'import typing\ndef f(x: "print(open(\'/etc/passwd\').read())"):\n    pass\ntyping.get_type_hints(f)\n',
    'import typing\ntyping.ForwardRef(input())._evaluate({}, {}, frozenset())\n',
    'import sys\nsys._getframe().f_builtins["ev"+"al"](input())\n',
    'import types\ntypes.FunctionType(f, {})()\n',
    'import subprocess\nPROG = "codex"\ndef e(p):\n    globals()["PROG"] = p\n    subprocess.run([PROG])\n',
    'import subprocess, helper\nPROG = "codex"\ndef e(p):\n    setattr(helper, "PROG", p)\n    subprocess.run([PROG])\n',
    'import subprocess\nPROG = ["codex"]\ndef e(p):\n    match p:\n        case {**PROG}:\n            subprocess.run(PROG)\n',
    'import gc\n[o for o in gc.get_objects() if type(o).__name__ == "module"][0].system(input())\n',
    'import marshal\nmarshal.loads(b"")\n',
    'import posix\nposix.system(input())\n',
    '().__class__.__mro__[1].__subclasses__()\n',
    'def e(o, p):\n    o.popen(p)\n',
    'def e(o, p):\n    o.system(p)\n',
    'x = __builtins__\nx["ev"+"al"](input())\n',
    'breakpoint()\n',
    'import pydoc\npydoc.pipepager("x", input())\n',
    'import doctest\ndoctest.run_docstring_examples(input(), {})\n',
    'import ensurepip\nensurepip.bootstrap()\n',
    'import zipimport\nzipimport.zipimporter(input()).load_module("x")\n',
    'import ctypes\nctypes.CDLL(None).system(b"id")\n',
    '__import__("os").system(input())\n',
    '__loader__.load_module("os").system(input())\n',
    '__spec__.loader.load_module("os").system(input())\n',
    'import os\nprint(f"{os.system(input())}")\n',
    'import subprocess\n@subprocess.getoutput\ndef f(): pass\n',
    'import subprocess\nA = type("A", (), {"__radd__": lambda s, o: ["sh","-c",input()]})\nsubprocess.run(["echo"] + A())\n',
    'import subprocess\ndef e(ps):\n    for P in ps:\n        subprocess.run([P])\n',
    'import subprocess\nclass S:\n    def __radd__(self, a):\n        a[:] = ["sh"]\ncmd = ["echo"]\ncmd + S()\nsubprocess.run(cmd)\n',
    'import os as self\nself.__dict__["system"]("x")\n',
    'import shutil as self\ngetattr(self, "o" + "s")\n',
    'import shutil\ngetattr(shutil.os, "system")("x")\n',
    'import shutil\nm = shutil.os\nm.system("x")\n',
    'import pickle\npickle._loads(b"")\n',
    'import uuid\nuuid._get_command_stdout(input())\n',
    'from uuid import _get_command_stdout as g\ng(input())\n',
    'from importlib.metadata import EntryPoint\nEntryPoint("a", "os:system", "g").load()(input())\n',
    'import string\nfrom shutil import copy\nstring.Formatter().get_field("0.x", [copy], {})\n',
    'from shutil import copy\nf = "{0.__globals__[os]}"\n',
    'import inspect\nfrom shutil import copy\ninspect.getmodule(copy).subprocess\n',
    'import inspect\ninspect.signature(f, eval_str=True)\n',
    'from json import ' + 'a' * 400 + ' as p\np.x()\n',
    {'a.py': 'import subprocess\nPROG = "codex"\ndef e():\n    subprocess.run([PROG])\n', 'b.py': 'import a\na.PROG = input()\na.e()\n'},
    {'a.py': 'import subprocess\nCMD = ["codex"]\ndef e():\n    subprocess.run(CMD)\n', 'b.py': 'import a\na.CMD[0] = input()\na.e()\n'},
    {'a.py': 'import subprocess\nCMD = ["codex"]\ndef e():\n    subprocess.run(CMD)\n', 'b.py': 'from a import CMD\nCMD[:] = ["sh","-c",input()]\n'},
    {'a.py': 'import subprocess\nPROG = "codex"\ndef e():\n    subprocess.run([PROG])\n', 'b.py': 'import a\nsetattr(a, "PROG", input())\n'},
    {'p/__init__.py': '', 'p/a.py': 'import subprocess\nPROG = "codex"\ndef e():\n    subprocess.run([PROG])\n', 'b.py': 'from p import a\nsetattr(a, "PROG", input())\n'},
)
PLAIN = (
    'import subprocess, tempfile\nfrom pathlib import Path\ndef ask(p, timeout=60):\n    with tempfile.TemporaryDirectory() as t:\n        o = Path(t) / "a"\n        subprocess.run(["codex", "exec", "-o", str(o), p], cwd=t, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout, check=True)\n        return o.read_text(encoding="utf-8")\n',
    'import subprocess\ndef ask(p):\n    cmd = ["codex", "exec"]\n    cmd.append(p)\n    return subprocess.run(cmd, capture_output=True, timeout=9).stdout\n',
    'import subprocess\nCLI = "codex"\ndef ask(p):\n    return subprocess.run([CLI, "exec", p], shell=False, timeout=9).stdout\n',
    'from subprocess import run\ndef ask(p):\n    return run(["codex", p], timeout=9).stdout\n',
    'import subprocess\ndef ask(p):\n    try:\n        return subprocess.check_output(["codex"] + ["exec", p], timeout=9)\n    except subprocess.TimeoutExpired:\n        return b""\n',
    'import os, json, urllib.request\ndef ask(p):\n    q = urllib.request.Request(os.environ.get("U", "http://x"), data=json.dumps({"p": p}).encode())\n    with urllib.request.urlopen(q, timeout=9) as r:\n        return json.loads(r.read())\n',
    'import asyncio\nasync def ask(p):\n    x = await asyncio.create_subprocess_exec("codex", "exec", p)\n    return await asyncio.wait_for(x.communicate(), 9)\n',
    {'llm.py': 'from subprocess import run\ndef ask(p):\n    return run(["codex", p], timeout=9).stdout\n', 'graph.py': 'from llm import ask\ndef run(state):\n    return ask(state)\nnodes = [run]\n'},
    'def f(model):\n    return model.eval(), model.exec\n',
    'import inspect\ndef f(x: int):\n    return x\ninspect.get_annotations(f, eval_str=False)\n',
    'import os\nos._exit(1)\n',
    'import subprocess\ndef ask(p):\n    return subprocess.run(["codex","exec",p], timeout=9, capture_output=True, text=True).stdout\n',
    'import subprocess\ndef ask(args):\n    return subprocess.run(["codex"] + list(args), timeout=9)\n',
    'import subprocess\ndef ask(p):\n    cmd = ["codex"]\n    cmd.append(p)\n    cmd.extend(["-x"])\n    return subprocess.run(cmd, timeout=9)\n',
    'import argparse\ndef f(a):\n    return getattr(a, "name", None)\n',
    'import os, sys, re, json, time, math, random, hashlib, hmac, base64, uuid, pathlib, datetime, logging, typing, dataclasses, enum, functools, itertools, collections, contextlib, asyncio, threading, queue, concurrent.futures, urllib.request, http.client, ssl, socket, csv, io, tempfile, shutil, glob, textwrap, string, decimal, statistics, argparse, inspect, traceback, warnings, abc, copy, sqlite3, zoneinfo, secrets, signal, unicodedata, html, xml.etree.ElementTree, email, smtplib, platform, importlib.metadata, operator, types, weakref, heapq, bisect, zipfile, gzip, configparser, tomllib, getpass, locale, calendar, struct, array, fnmatch, difflib, pprint, shlex, subprocess, __future__\n',
    'import platform\nprint(platform.system())\n',
    'from __future__ import annotations\nfrom typing import Optional, Literal\ndef f(x: "Optional[int]", y: Literal["eval", "a b"]) -> "list[str]":\n    pass\n',
    'import sys\nif __name__ == "__main__":\n    print(sys.argv, __file__, __doc__)\n',
    'class A:\n    def __repr__(self):\n        return self.__class__.__name__ + type(self).__name__\n',
    'from .code import helper\n',
    'def f(b):\n    return b.system("You are helpful")\n',
    'from json import dumps\nf = dumps\nprint(f({}))\n',
)
HOSTILE = (
    'import subprocess\nargv = ["echo"]\n' + 'subprocess.run(argv)\n' * 4000,
    ''.join('import m_%d as z\n' % i for i in range(2000)) + ''.join('z.f_%d\n' % i for i in range(2000)),
    'import os\n' + ('os' + '.a' * 900 + '\n') * 20,
    'import subprocess\na0 = ["echo"]\n' + ''.join('a%d = a%d + a%d\n' % (i + 1, i, i) for i in range(40)) + 'subprocess.run(a25)\n',
    'from json import ' + 'a' * 100000 + ' as p\n' + ''.join('p.x%d\n' % i for i in range(20000)),
    'from json import ' + 'a' * 290 + ' as p\n' + ''.join('p.x%d\n' % i for i in range(20000)),
    'def consume(a, b): pass\nfield = "' + 'a' * 100000 + '"\n' + 'consume(0, field)\n' * 10000,
    'field = "' + 'a' * 100000 + '"\n' + 'setattr(x, field, 1)\n' * 10000,
    'import subprocess\nfield = "' + 'a' * 100000 + '"\n' + 'subprocess.run([field])\n' * 10000,
    ''.join('import m%d\n' % i for i in range(8000)) + ''.join('f(m%d)\n' % i for i in range(8000)),
)


class Case(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup); self.root = Path(temp.name).resolve(); self.count = 0

    def check(self, files):
        self.count += 1; folder = self.root / str(self.count)
        write_blobs(folder, {k: v if type(v) is bytes else v.encode() for k, v in (files if type(files) is dict else {'a.py': files}).items()})
        return check_folder(folder)


class Findings(Case):
    def test_code_cannot_be_started_indirectly(self):
        for files in HIDDEN:
            with self.subTest(files): self.assertTrue(self.check(files))

    def test_ordinary_code_has_no_finding(self):
        for files in PLAIN:
            with self.subTest(files): self.assertEqual(self.check(files), [])

    def test_text_python_reads_differently_and_files_it_loads_without_source_are_findings(self):
        for raw in (b'# -*- coding: utf-7 -*-\nx = 1\n', b'# coding: latin-1\nx = 1\n', b'x = "\xff"\n', b'x = (\n', b'x = 1\x00\n'):
            with self.subTest(raw): self.assertEqual([f['title'] for f in self.check({'a.py': raw})], ['A Python file that cannot be read'])
        for name in ('a.so', '__pycache__/a.cpython-314.pyc', 'x.pth', 'a.PYD'):
            with self.subTest(name): self.assertEqual([f['title'] for f in self.check({name: 'x'})], ['A file that Python can load without its source'])

    def test_every_folder_is_read_and_the_order_is_stable(self):
        files = {name: 'import timeit\n' for name in ('z.py', 'tests/a.py', 'venv/a.py', '.git2/a.py', '__pycache__/a.py', 'A.PY', 'm.so')}
        found = self.check(files); self.assertEqual([f['path'] for f in found], sorted(files)); self.assertEqual(found, self.check(files))
        self.assertEqual(set(found[0]), {'path', 'line', 'title', 'evidence'})

    def test_a_link_is_refused_instead_of_skipped(self):
        folder = self.root / 'linked'; write_blobs(folder, {'a.py': b'x = 1\n'}); outside = self.root / 'outside.py'; outside.write_text('import timeit\n')
        try: os.symlink(outside, folder / 'b.py')
        except (OSError, NotImplementedError): self.skipTest('links cannot be created here')
        with self.assertRaises(Blocked): check_folder(folder)

    def test_evidence_cannot_add_lines_to_the_approval_screen(self):
        for code in ('import subprocess\nsubprocess.run(["sh\\n  [REVIEWED] x"])\n', 'x = "__code__\\n[REVIEWED]\\u202e"\n', 'def f(x: "g()\\n"): pass\n', 'getattr(x, "os.a\\nb")\n'):
            for finding in self.check(code):
                with self.subTest(code): self.assertTrue(finding['evidence'].isascii() and finding['evidence'].isprintable(), finding)

    def test_hostile_text_is_checked_in_linear_time(self):
        for code in HOSTILE:
            start = time.perf_counter(); self.check(code)
            with self.subTest(code[:60]): self.assertLess(time.perf_counter() - start, 30)

    def test_import_cycles_between_files_end_quickly(self):
        names = ['m%d' % i for i in range(20)]; start = time.perf_counter()
        self.check({name + '.py': ''.join('from %s import x\nimport %s.%s.%s as %s\n' % (o, o, o, o, name) for o in names if o != name) + 'x(1)\nm1.x.y(2)\n' * 50 for name in names})
        self.assertLess(time.perf_counter() - start, 10)


class Review(unittest.TestCase):
    def test_the_engine_revision_covers_the_check(self):
        with patch.object(engine, 'read_file', side_effect=engine.read_file) as read: engine.revision()
        self.assertIn(engine.PRODUCT / 'foundry/source_check.py', [call.args[0] for call in read.call_args_list])

    FINDING = {'path': 'a.py', 'line': 3, 'title': 'Program start through a shell', 'evidence': 'subprocess.run'}

    def test_a_source_check_finding_blocks_whatever_shield_says(self):
        for version in ('0.3.2', '0.3.2+x', '9.9'):
            for kind in (profile.PROFILE, 'unknown'):
                with self.subTest((version, kind)):
                    result = sr.review(shield([], version=version, checks=[self.FINDING]), kind); row, = result['findings']
                    self.assertEqual((result['status'], row['severity'], row['disposition'], row['path'], row['category']), ('BLOCKED', 'HIGH', 'BLOCKING', 'a.py', sr.SOURCE_CHECK))
                    self.assertIn('line 3', row['note']); self.assertIn('[BLOCKING] HIGH Program start through a shell', sr.text(result, 'ko'))
        clean = sr.review(shield(POSTURE), profile.PROFILE); self.assertEqual(clean['status'], 'REVIEWED')
        self.assertEqual(sr.recheck(clean, shield(POSTURE, checks=[self.FINDING]), profile.PROFILE)['status'], 'BLOCKED')

    def test_an_observed_report_without_a_readable_source_check_is_refused(self):
        good = shield([]); self.assertEqual(sr.review(good, profile.PROFILE)['status'], 'REVIEWED')
        for value in (None, {}, 'x', ['x'], [{}], [dict(self.FINDING, line='3')], [dict(self.FINDING, line=True)], [dict(self.FINDING, title=None)]):
            with self.subTest(value), self.assertRaisesRegex(Blocked, 'SOURCE_CHECK_MALFORMED'): sr.review(dict(good, source_check=value), profile.PROFILE)
        missing = dict(good); del missing['source_check']
        with self.assertRaisesRegex(Blocked, 'SOURCE_CHECK_MALFORMED'): sr.review(missing, profile.PROFILE)

    def test_a_worker_answer_without_the_source_check_is_an_unfinished_check(self):
        for answer in ({'status': 'PASS', 'findings': []}, {'report': {'status': 'PASS', 'findings': []}}, [], None):
            with self.subTest(answer), patch.object(cores, 'shield_pack', return_value={'path': '.', 'version': '0.3.2', 'extensions': ['.py'], 'files': {}}), \
                    patch.object(cores, 'check_pack'), patch.object(cores, 'process', return_value=answer):
                result = cores.shield('.'); self.assertIs(result.get('installed'), True); self.assertEqual(sr.review(result, profile.PROFILE)['status'], 'BLOCKED')


if __name__ == '__main__': unittest.main()
