'use strict';
// Commands of PADOS Core itself (pados device pair, pados model authorize, ...), run by the installed runtime with this
// installation's configuration. Core asks its questions at this terminal and decides everything; nothing is read or
// interpreted here. Mirrors CORE_GROUPS in src/pados/install/cli.py (a test keeps them equal).

const { spawn } = require('node:child_process');
const { PadosError } = require('../errors');
const { activeRuntime, childEnv, pythonArgs } = require('../runtime');

const CORE_GROUPS = ['context', 'device', 'exclusive', 'external', 'factory', 'key', 'loop', 'machine', 'mcp', 'memory', 'model',
  'node', 'project', 'remote', 'runtime', 'skill', 'worker'];

function core(name) {
  return (ctx) => {
    const runtime = activeRuntime(ctx.home, ctx.env);
    const env = childEnv(ctx.home, ctx.env);
    if (runtime.dev && ctx.env.PADOS_CLI_DEV_PYTHONPATH) env.PYTHONPATH = ctx.env.PADOS_CLI_DEV_PYTHONPATH;
    // The current directory stays the user's: file arguments are relative to it.
    const child = spawn(runtime.python, pythonArgs(runtime, ['core', '--home', ctx.home, name, ...ctx.positionals]),
      { env, stdio: 'inherit' });
    const wait = () => {}; // Ctrl+C reaches the command too; it ends in its own order (pados exclusive run restores first)
    process.on('SIGINT', wait);
    return new Promise((resolve, reject) => {
      child.on('error', (error) => reject(new PadosError('RUNTIME_COMMAND_FAILED', { details: { error: error.message } })));
      child.on('close', (status) => resolve(status === null ? 1 : status));
    }).finally(() => process.removeListener('SIGINT', wait));
  };
}

module.exports = { CORE_GROUPS, core };
