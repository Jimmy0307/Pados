'use strict';
// pados backup / pados restore: thin wrappers over pados.install.backup_cli (which never replaces existing data).
// A passphrase never passes through this process: the runtime asks for it at the terminal, or reads the file or
// descriptor the owner names.

const path = require('node:path');
const { PadosError } = require('../errors');
const { activeRuntime, runPython } = require('../runtime');
const services = require('../services');
const { write } = require('../output');

const KEY_VALUES = ['pg-bin', 'passphrase-file', 'passphrase-fd', 'recovery-key-file'];
const BACKUP_SPEC = {
  booleans: ['encrypt', 'recovery-key', 'use-recovery-key', 'without-projects'],
  values: ['to', 'verify', 'change-passphrase', 'new-passphrase-file', ...KEY_VALUES],
};
const RESTORE_SPEC = { booleans: ['use-recovery-key', 'activate'], values: ['from', 'suffix', 'files-to', ...KEY_VALUES] };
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

function call(ctx, args) {
  const { json } = runPython(activeRuntime(ctx.home, ctx.env), ctx.home, [...args, ...keyArguments(ctx.flags)], {
    env: ctx.env, timeoutMs: TIMEOUT_MS, terminal: true, keyFd: keyDescriptor(ctx.flags),
  });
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

async function backup(ctx) {
  const { to, verify, changePassphrase } = ctx.flags;
  if ([to, verify, changePassphrase].filter(Boolean).length !== 1) {
    throw usage('Give one of --to PATH, --verify PATH or --change-passphrase FILE.');
  }
  const state = services.readState(ctx.home);
  if (to && state && services.isOwned(state)) throw new PadosError('SERVICES_RUNNING');
  const action = to ? ['--to', to] : verify ? ['--verify', verify] : ['--change-passphrase', changePassphrase];
  const result = call(ctx, ['backup', action[0], path.resolve(action[1])]);
  write(ctx.json ? JSON.stringify(result, null, 2) : backupText(result));
  return 0;
}

function activationText(activation) {
  if (activation === undefined) return '';
  if (activation.status !== 'ACTIVATED') {
    return `\nThe data is restored, but it is not in use (${activation.code}). Put the lines above into config/pados.env yourself.`;
  }
  const steps = activation.checklist.map((item, index) => `  ${index + 1}. ${item.text}${item.command ? ` [${item.command}]` : ''}`);
  return `\nconfig/pados.env uses the restored data now. The file as it was: ${activation.previous_config}\nStill to do here:\n${steps.join('\n')}`;
}

async function restore(ctx) {
  const { from, suffix, filesTo, activate } = ctx.flags;
  if (!from || !suffix || !filesTo) throw usage('Give --from PATH, --suffix NAME and --files-to DIR.');
  const state = services.readState(ctx.home);
  if (activate && state && services.isOwned(state)) throw new PadosError('SERVICES_RUNNING');
  const result = call(ctx, ['restore', '--from', path.resolve(from), '--suffix', suffix, '--files-to', path.resolve(filesTo),
    ...(activate ? ['--activate'] : [])]);
  write(ctx.json ? JSON.stringify(result, null, 2)
    : `Restored into ${Object.values(result.databases).join(', ')} and ${result.files_to}.\n`
      + `${Object.entries(result.settings).map(([key, value]) => `  ${key}=${value}`).join('\n')}\n${result.next}${activationText(result.activation)}`);
  return 0;
}

module.exports = { BACKUP_SPEC, RESTORE_SPEC, activationText, backup, restore, keyArguments };
