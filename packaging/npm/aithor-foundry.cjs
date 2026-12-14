#!/usr/bin/env node
'use strict';

// Never interpolate paths or user input into shell commands.
const { spawnSync } = require('node:child_process');
const path = require('node:path');
const fs = require('node:fs');
const args = process.argv.slice(2);
const windows = process.platform === 'win32';

function locate(name) {
  for (const dir of (process.env.PATH || '').split(path.delimiter)) {
    if (!path.isAbsolute(dir)) continue;
    const target = path.join(dir, windows ? name + '.exe' : name);
    try {
      fs.accessSync(target, fs.constants.X_OK);
      if (fs.statSync(target).isFile()) return target;
    } catch { /* next PATH entry */ }
  }
}

function main() {
  const selected = process.env.FOUNDRY_PYTHON;
  if (selected !== undefined && !path.isAbsolute(selected)) {
    console.error('FOUNDRY_PYTHON must be the absolute path of a CPython executable.');
    return 2;
  }
  const choices = selected !== undefined ? [[selected]] : windows ?
    [[locate('py'), '-3'], [locate('python')]] :
    ['python3', 'python3.14', 'python3.13', 'python3.12'].map(name => [locate(name)]);
  for (const [exe, ...prefix] of choices) {
    if (!exe) continue;
    const child = spawnSync(exe, [...prefix, '-I', '-B', '-X', 'utf8',
      path.join(__dirname, 'launch.py'), ...args], { shell: false, stdio: 'inherit' });
    // Only this launcher's pre-import version check returns 86. Never retry a user action.
    if (child.status === 86) continue;
    if (child.error) {
      console.error('Python launch failed: ' + child.error.code);
      return 2;
    }
    return child.status ?? (child.signal === 'SIGINT' ? 130 : 1);
  }
  console.error('CPython 3.12+ is required. Set FOUNDRY_PYTHON to its absolute path. No runtime was installed.');
  return 2;
}

process.exitCode = main();
