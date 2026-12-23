'use strict';
// pados storage: preview, then a confirmation that repeats the preview's hash (pados.operations.storage_cleanup and
// pados.operations.backup_sets decide; this file only passes the arguments on).

const { PadosError } = require('../errors');
const { withDatabase } = require('../database');
const { activeRuntime, runPython } = require('../runtime');
const { write } = require('../output');

const SPEC = { booleans: [], values: ['confirm', 'at'] };
const TIMEOUT_MS = 4 * 3600 * 1000;

function usage(cause) {
  return new PadosError('USAGE', { cause, exitCode: 2 });
}

function storageArguments(positionals, flags) {
  const [action, name, ...more] = positionals;
  if (action === 'cleanup' && name === undefined) {
    if (Boolean(flags.confirm) !== Boolean(flags.at)) throw usage('Give --confirm and --at together, as the preview shows them.');
    return ['storage', 'cleanup', ...(flags.confirm ? ['--confirm', flags.confirm, '--at', flags.at] : [])];
  }
  if (action === 'move-backup' && name && more.length === 0 && !flags.at) {
    return ['storage', 'move-backup', '--name', name, ...(flags.confirm ? ['--confirm', flags.confirm] : [])];
  }
  throw usage('Use "pados storage cleanup" or "pados storage move-backup NAME".');
}

function text(result) {
  if (result.deleted !== undefined) return `Deleted ${result.deleted} files (${result.bytes_freed} bytes).`;
  if (result.generated_at) {
    const lines = result.files.map((file) => `${file.class}  ${file.name}  ${file.bytes} bytes`);
    lines.push(`${result.items} files, ${result.bytes} bytes. Nothing was deleted.`);
    if (result.items) {
      lines.push(`To delete exactly these within 15 minutes:\n  pados storage cleanup --confirm ${result.plan_hash} --at ${result.generated_at}`);
    }
    return lines.join('\n');
  }
  if (result.plan_hash) {
    return `${result.from} -> ${result.to} (${result.files.length} files, ${result.bytes} bytes). Nothing was moved. To move it:\n`
      + `  pados storage move-backup "${result.name}" --confirm ${result.plan_hash}`;
  }
  return result.status === 'MOVED' ? `Moved to ${result.to}.`
    : `Copied to ${result.to} and checked, but the original could not be deleted.`;
}

async function run(ctx) {
  const args = storageArguments(ctx.positionals, ctx.flags);
  const runtime = activeRuntime(ctx.home, ctx.env);
  const { json } = await withDatabase(ctx, runtime, () => runPython(runtime, ctx.home, args, { env: ctx.env, timeoutMs: TIMEOUT_MS }));
  if (json.ok !== true) throw new PadosError('STORAGE_FAILED', { cause: `${json.message} (${json.code})`, details: json });
  write(ctx.json ? JSON.stringify(json, null, 2) : text(json));
  return 0;
}

module.exports = { SPEC, run, storageArguments };
