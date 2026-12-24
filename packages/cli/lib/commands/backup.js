'use strict';
// pados backup / pados restore: thin wrappers over pados.install.backup_cli (which never replaces existing data).
// A passphrase never passes through this process: the runtime asks for it at the terminal, or reads the file or
// descriptor the owner names.

const path = require('node:path');
const { PadosError } = require('../errors');
const { withDatabase } = require('../database');
const { withLifecycle } = require('../lifecycle-lock');
const recovery = require('../recovery');
const { activeRuntime, runPython } = require('../runtime');
const services = require('../services');
const { write } = require('../output');

const KEY_VALUES = ['pg-bin', 'passphrase-file', 'passphrase-fd', 'recovery-key-file'];
const BACKUP_SPEC = {
  booleans: ['encrypt', 'recovery-key', 'use-recovery-key', 'without-projects'],
  values: ['to', 'verify', 'change-passphrase', 'new-passphrase-file', ...KEY_VALUES],
};
const RESTORE_SPEC = { booleans: ['use-recovery-key', 'activate', 'switch-back', 'original'], values: ['from', 'suffix', 'files-to', ...KEY_VALUES] };
const TIMEOUT_MS = 4 * 3600 * 1000;

function usage(cause) {
  return new PadosError('USAGE', { cause, exitCode: 2 });
}

function keyDescriptor(flags) {
  if (flags.passphraseFd === undefined) return null;
  if (!/^\d{1,3}$/.test(flags.passphraseFd)) throw usage('--passphrase-fd needs the number of an open descriptor.');
  return Number(flags.passphraseFd);
}

function keyArguments(flags) {
  const args = [];
  for (const [flag, name] of [['pgBin', '--pg-bin'], ['passphraseFile', '--passphrase-file'],
    ['recoveryKeyFile', '--recovery-key-file'], ['newPassphraseFile', '--new-passphrase-file']]) {
    if (flags[flag]) args.push(name, path.resolve(flags[flag]));
  }
  if (flags.passphraseFd !== undefined) args.push('--passphrase-fd', String(keyDescriptor(flags)));
  for (const [flag, name] of [['encrypt', '--encrypt'], ['recoveryKey', '--recovery-key'], ['useRecoveryKey', '--use-recovery-key'],
    ['withoutProjects', '--without-projects']]) {
    if (flags[flag]) args.push(name);
  }
  return args;
}

async function call(ctx, args) {
  const runtime = activeRuntime(ctx.home, ctx.env);
  const { json } = await withDatabase(ctx, runtime, () => runPython(runtime, ctx.home, [...args, ...keyArguments(ctx.flags)], {
    env: ctx.env, timeoutMs: TIMEOUT_MS, terminal: true, keyFd: keyDescriptor(ctx.flags),
  }));
  if (json.ok !== true) throw new PadosError('BACKUP_FAILED', { cause: `${json.message} (${json.code})`, details: json });
  return json;
}

function backupText(result) {
  if (result.status === 'PASSPHRASE_CHANGED') return `The passphrase was changed. ${result.note}`;
  const count = `${result.databases.length} databases, ${result.files} files`;
  if (result.status === 'VERIFIED') {
    const damaged = result.key_area === 'ONE_COPY_DAMAGED'
      ? ' One of its two key areas is damaged: change the passphrase to repair it, or make a new backup.' : '';
    return `Backup verified: ${count}.${damaged}`;
  }
  const protection = result.encrypted
    ? 'It is encrypted. PADOS does not keep the passphrase: without it (or the recovery key) nobody can read this backup.'
    : 'It is not encrypted.';
  return `Backup saved to ${result.path} (${count}). ${protection} Left out: ${JSON.stringify(result.left_out)}`;
}

// Nothing starts, stops or updates PADOS meanwhile, and an update that was interrupted is settled first.
function whileStopped(ctx, command, work) {
  return withLifecycle(ctx, command, async () => {
    const state = services.readState(ctx.home);
    if (state && services.isOwned(state)) throw new PadosError('SERVICES_RUNNING');
    if (await recovery.recover(ctx) === 'NO_BACKUP') throw new PadosError('UPDATE_NOT_FINISHED');
    return work();
  });
}

async function backup(ctx) {
  const { to, verify, changePassphrase } = ctx.flags;
  if ([to, verify, changePassphrase].filter(Boolean).length !== 1) {
    throw usage('Give one of --to PATH, --verify PATH or --change-passphrase FILE.');
  }
  const action = to ? ['--to', to] : verify ? ['--verify', verify] : ['--change-passphrase', changePassphrase];
  const work = () => call(ctx, ['backup', action[0], path.resolve(action[1])]);
  const result = to ? await whileStopped(ctx, 'backup', work) : await work();
  write(ctx.json ? JSON.stringify(result, null, 2) : backupText(result));
  return 0;
}

function activationText(activation) {
  if (activation === undefined) return '';
  if (activation.status !== 'ACTIVATED') {
    return `\nThe data is restored, but it is not in use (${activation.code}). Put the lines above into config/pados.env yourself.`;
  }
  const steps = activation.checklist.map((item, index) => `  ${index + 1}. ${item.text}${item.command ? ` [${item.command}]` : ''}`);
  const kept = activation.previous_config ? `\nconfig/pados.env uses the restored data now. The file as it was: ${activation.previous_config}` : '';
  return `${kept}\nStill to do here:\n${steps.join('\n')}`;
}

async function restore(ctx) {
  const { from, suffix, filesTo, activate, switchBack, original } = ctx.flags;
  if (original && !switchBack) throw usage('--original belongs to --switch-back.');
  if (switchBack ? from || activate : !from || (!activate && (!suffix || !filesTo))) {
    throw usage('Give --from PATH --activate, or --from PATH, --suffix NAME and --files-to DIR, or --switch-back alone.');
  }
  if (switchBack) {
    const back = await whileStopped(ctx, 'restore', () => call(ctx, ['restore', '--switch-back', ...(original ? ['--original'] : [])]));
    write(ctx.json ? JSON.stringify(back, null, 2) : `PADOS uses again what it used before. ${back.next}`);
    return 0;
  }
  const work = () => call(ctx, ['restore', '--from', path.resolve(from), ...(activate ? ['--activate'] : []),
    ...(suffix ? ['--suffix', suffix] : []), ...(filesTo ? ['--files-to', path.resolve(filesTo)] : [])]);
  const result = activate ? await whileStopped(ctx, 'restore', work) : await work();
  write(ctx.json ? JSON.stringify(result, null, 2)
    : `Restored into ${Object.values(result.databases).join(', ')} and ${result.files_to}.\n`
      + `${activate ? 'PADOS uses the restored copy now:\n' : ''}${Object.entries(result.settings).map(([key, value]) => `  ${key}=${value}`).join('\n')}\n${result.next}${activationText(activate ? result : undefined)}`);
  return 0;
}

module.exports = { BACKUP_SPEC, RESTORE_SPEC, activationText, backup, restore, keyArguments };
