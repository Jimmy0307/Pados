'use strict';
// pados ai: Core asks and decides everything (src/pados/cli/ai_setup). When the person there agreed to a restart, the command ends
// with RESTART, and PADOS is stopped and started here, after the command gave its database back.

const { core } = require('./core');
const lifecycle = require('./lifecycle');

const RESTART = 75; // mirrors src/pados/cli/ai_setup/cli.py (a test keeps them equal)

async function restart(ctx, steps = lifecycle) {
  await steps.down(ctx);
  return steps.up(ctx);
}

async function run(ctx) {
  const status = await core('ai', { PADOS_CLI_CAN_RESTART: '1' })(ctx);
  return status === RESTART ? restart(ctx) : status;
}

module.exports = { RESTART, restart, run };
