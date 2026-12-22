'use strict';
// pados backup / pados restore: thin wrappers over pados.install.backup (which never replaces existing data).

const path = require('node:path');
const { PadosError } = require('../errors');
const { activeRuntime, runPython } = require('../runtime');
const services = require('../services');
const { write } = require('../output');

const BACKUP_SPEC = { booleans: [], values: ['to', 'verify', 'pg-bin'] };
const RESTORE_SPEC = { booleans: [], values: ['from', 'suffix', 'files-to', 'pg-bin'] };
const TIMEOUT_MS = 4 * 3600 * 1000;

function call(ctx, args) {
  const extra = ctx.flags.pgBin ? ['--pg-bin', path.resolve(ctx.flags.pgBin)] : [];
  const { json } = runPython(activeRuntime(ctx.home, ctx.env), ctx.home, [...args, ...extra], { env: ctx.env, timeoutMs: TIMEOUT_MS });
  if (json.ok !== true) throw new PadosError('BACKUP_FAILED', { cause: `${json.message} (${json.code})`, details: json });
  return json;
}

async function backup(ctx) {
  const { to, verify } = ctx.flags;
  if (Boolean(to) === Boolean(verify)) throw new PadosError('USAGE', { cause: 'Give either --to DIR or --verify DIR.', exitCode: 2 });
  const state = services.readState(ctx.home);
  if (to && state && services.isOwned(state)) throw new PadosError('SERVICES_RUNNING');
  const result = call(ctx, ['backup', ...(to ? ['--to', path.resolve(to)] : ['--verify', path.resolve(verify)])]);
  write(ctx.json ? JSON.stringify(result, null, 2) : to
    ? `Backup saved to ${result.path} (${result.databases.length} databases, ${result.files} files). It is not encrypted. Left out: ${JSON.stringify(result.left_out)}`
    : `Backup verified: ${result.databases.length} databases, ${result.files} files.`);
  return 0;
}

async function restore(ctx) {
  const { from, suffix, filesTo } = ctx.flags;
  if (!from || !suffix || !filesTo) throw new PadosError('USAGE', { cause: 'Give --from DIR, --suffix NAME and --files-to DIR.', exitCode: 2 });
  const result = call(ctx, ['restore', '--from', path.resolve(from), '--suffix', suffix, '--files-to', path.resolve(filesTo)]);
  write(ctx.json ? JSON.stringify(result, null, 2)
    : `Restored into ${Object.values(result.databases).join(', ')} and ${result.files_to}.\n${result.next}`);
  return 0;
}

module.exports = { BACKUP_SPEC, RESTORE_SPEC, backup, restore };
