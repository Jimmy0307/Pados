'use strict';
// pados ai: Core asks and decides everything (src/pados/cli/ai_setup). When the person there agreed to a restart, the command ends
// with RESTART, and PADOS is stopped and started here, after the command gave its database back.

const { PadosError } = require('../errors');
const { write } = require('../output');
const services = require('../services');
const { core } = require('./core');
const lifecycle = require('./lifecycle');

const RESTART = 75; // mirrors src/pados/cli/ai_setup/cli.py (a test keeps them equal)

const running = (ctx) => services.isOwned(services.readState(ctx.home));
const STEPS = { running, down: lifecycle.down, up: lifecycle.up, say: write };

// Core offers a restart only when it is told that there is a running PADOS to restart.
const startEnv = (ctx) => (running(ctx) ? { PADOS_CLI_CAN_RESTART: '1' } : {});

async function restart(ctx, steps = STEPS) {
  if (!steps.running(ctx)) { // it ended while the person answered
    steps.say('PADOS was not running, so it was not started. The settings count from its next start. / PADOS 沒有在執行，所以沒有啟動它。設定會在下次啟動時生效。');
    return 0;
  }
  await steps.down(ctx);
  try {
    return await steps.up(ctx);
  } catch (error) {
    if (!(error instanceof PadosError)) throw error;
    throw new PadosError(error.code, { details: error.details,
      cause: `PADOS is stopped and did not start again. ${error.message} / PADOS 已停止，但沒有成功重新啟動。您的設定已儲存。`,
      action: `open "PADOS" in the Start menu, or run: pados up. If it does not start: ${error.action} / 請從開始功能表開啟「PADOS」，或執行 pados up；仍無法啟動時請執行 pados doctor` });
  }
}

async function run(ctx) {
  const status = await core('ai', startEnv(ctx))(ctx);
  return status === RESTART ? restart(ctx) : status;
}

module.exports = { RESTART, restart, run, startEnv };
