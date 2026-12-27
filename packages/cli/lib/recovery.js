'use strict';
// An update, a rollback or an exchange of databases that was killed (a crash, a power failure, a timeout). current.json has
// a `pending` record from before the first change until the end. As long as it is there, no command uses the databases;
// the next `up`, `update`, `backup` or `restore` first takes the update back, or completes the rollback.

const fs = require('node:fs');
const path = require('node:path');
const { PadosError } = require('./errors');
const { call } = require('./database-calls');
const { layout } = require('./home');
const { openFolders } = require('./private-folders');
const { activeRuntime, directoryOf, readCurrent, runPython, runtimeAt, versionDir, writeCurrent } = require('./runtime');
const services = require('./services');

const DATA_TIMEOUT_MS = 4 * 3600 * 1000;

const exchangeFile = (home) => path.join(layout(home).state, 'database-exchange.json');

function interrupted(home) {
  const current = readCurrent(home);
  return Boolean((current && current.pending) || fs.existsSync(exchangeFile(home)));
}

function begin(home, current, pending) {
  writeCurrent(home, { ...current, pending: { ...pending, at: new Date().toISOString() } });
}

function withoutPending(current) {
  const { pending, ...rest } = current;
  return rest;
}

// What current.json says after a change of the active version.
function activated(current, next, by, backup = null) {
  return {
    schema: 'pados.cli.runtime-current.v1', version: next.version, directory: next.directory, previous: directoryOf(current),
    previous_version: current.version, backup, refused: current.refused || [],
    history: [...(current.history || []), { version: next.version, directory: next.directory, activated_at: new Date().toISOString(), by }],
  };
}

async function stopTrial(home) {
  try {
    await services.stopApi(home);
  } catch (error) {
    if (error.code !== 'NOT_RUNNING') throw error;
  }
}

// The version in use, or null: then the command itself says what is missing, or installs it.
function usable(ctx) {
  try {
    return activeRuntime(ctx.home, ctx.env);
  } catch (error) {
    if (error instanceof PadosError) return null;
    throw error;
  }
}

function whereTheBackupIs(backup) {
  if (fs.existsSync(backup)) return ` The backup is ${backup}`;
  return ` The backup is not at its place: ${backup}. If you moved it (for example to cold storage), put it back exactly there; the next pados up then finishes this by itself.`
    + ' 備份不在原本的位置。如果您移動過它（例如移到冷儲存），請放回上述位置，下次執行 pados up 就會自動完成。';
}

// Call it inside the lifecycle lock, first of all: it also opens the folders of an earlier start as administrator. Returns what was done, or null. `NO_BACKUP`: the owner chose an update without one.
async function recover(ctx) {
  const active = usable(ctx);
  if (active) openFolders(ctx, active);
  if (!interrupted(ctx.home)) return null;
  const current = readCurrent(ctx.home);
  const pending = current && current.pending;
  if (pending && !pending.backup && !fs.existsSync(exchangeFile(ctx.home))) return 'NO_BACKUP';
  await stopTrial(ctx.home); // the trial start of a killed update still runs
  const runtime = pending ? runtimeAt(versionDir(ctx.home, pending.runtime.directory), pending.runtime.version) : activeRuntime(ctx.home, ctx.env);
  const args = ['update-data', 'recover', ...(pending && pending.backup ? ['--backup', pending.backup] : [])];
  const database = call(ctx, runtime, 'start');
  let result;
  try {
    result = runPython(runtime, ctx.home, args, { env: ctx.env, timeoutMs: DATA_TIMEOUT_MS }).json;
  } catch (error) {
    result = { ok: false, code: error.code, cause: error.message };
  } finally {
    if (database.managed) call(ctx, runtime, 'stop');
  }
  if (result.ok !== true) {
    throw new PadosError('UPDATE_NOT_UNDONE', { details: result,
      cause: `An update was interrupted, and the databases could not be put back yet (${result.code}).${pending && pending.backup ? whereTheBackupIs(pending.backup) : ''}` });
  }
  if (!pending) return 'EXCHANGE_COMPLETED';
  const rest = withoutPending(current);
  writeCurrent(ctx.home, pending.kind === 'rollback' ? activated(rest, pending.next, 'rollback') : rest);
  return pending.kind === 'rollback' ? 'ROLLBACK_COMPLETED' : 'UPDATE_TAKEN_BACK';
}

module.exports = { interrupted, begin, recover, activated, withoutPending };
