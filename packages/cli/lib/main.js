'use strict';
// Command dispatch and the failure boundary (no raw stack traces unless --debug / PADOS_DEBUG=1).

const { parseArgs } = require('./args');
const { PadosError, answerFor, debugEnabled, formatFailure } = require('./errors');
const { resolveHome } = require('./home');
const { checkPlace, withInstallation } = require('./installation');
const init = require('./commands/init');
const lifecycle = require('./commands/lifecycle');
const update = require('./commands/update');
const misc = require('./commands/misc');
const backup = require('./commands/backup');
const storage = require('./commands/storage');
const ai = require('./commands/ai');
const { CORE_GROUPS, core } = require('./commands/core');

const HELP = `PADOS command line (npm bootstrap; PADOS Core is the authority)

Usage: pados <command> [options]

  init       install the runtime into PADOS_HOME, write configuration, migrate a reachable database
             --storage LIGHTWEIGHT|STANDARD|FULL_LOCAL  --min-free-bytes N  --non-interactive  --yes
             --db-host H --db-port P --db-user U --db-name N --db-password-ref secretref://env/NAME
             --db-passfile PATH  --create-databases  --skip-database  --api-port P  --reconfigure
             --browser-pairing  let a paired browser work without the control token (pados device pair)
             --managed-database  use the private PostgreSQL that the PADOS installer brings
  doctor     PASS / WARNING / BLOCKED per area (--json, --no-device)
  up         start PADOS in the background and wait for health (--timeout SECONDS)
  down       stop the PADOS processes this CLI started (--unless-in-use: not while another command uses the database)
  status     show service state and health
  update     activate the runtime shipped with this CLI; a forward database migration needs --migrate / --yes or an
             interactive yes, makes a checked backup first (--without-backup: none) and goes back by itself on failure
             --rollback  go back to the version before; --with-backup also takes the databases back
  backup     --to DIR  save the databases, stored files and project folders (--verify PATH checks a backup)
             --to FILE --encrypt  one file that only your passphrase opens; --recovery-key adds a second key, shown once
             --without-projects leaves the project folders out
             --change-passphrase FILE  give an encrypted backup another passphrase
  restore    only a backup that you made yourself: one of somebody else can run code in your PADOS
             --from PATH --suffix NAME --files-to DIR  into new databases and a new directory
             --from PATH --activate  also use the restored copy from now on; what was used before is kept, and what is left to do is listed
             --switch-back  use again what was used before --activate; with --original what was used before the first one
             both: --pg-bin DIR when pg_dump / pg_restore are not on PATH; the passphrase is asked for at the terminal
             or read from --passphrase-file FILE / --passphrase-fd N; --use-recovery-key [--recovery-key-file FILE]
  version    show CLI, runtime and PADOS versions
  uninstall  remove the application only (dry run unless --apply; --all-data prints a plan)
  storage    cleanup  show old logs, cache, restore leftovers and expired uploads that can go; deletes only with --confirm HASH --at TIME
             move-backup NAME  show the move of a backup to PADOS_COLD_STORAGE_ROOT; moves only with --confirm HASH

Commands of PADOS itself (each explains itself with --help):
  ai         setup: turn on AI step by step with numbered choices, a model of this computer or a cloud model
  device     pair this computer's browser, list and revoke paired devices
  key        security keys (Windows Hello, passkey, USB key) that accept results: confirm, list, revoke
  remote     open PADOS from another device of yours: init, serve, status
  knowledge  import-folder: bring the documents of a folder into a project; again only what is new or changed
  model      measure, register and authorize local AI models        runtime    model servers that PADOS starts and stops
  exclusive  run one large local model alone                         node       the local compute node
  secret     the database password and the control token in the key store of the operating system: set, rotate, show-control-token
  provider-key  the keys of model services in that key store: set, list, delete
  language-server  allow Pyright, basedpyright or TypeScript 7 of this computer for work requests: allow, list, remove
  mcp        let Claude Code, Codex or an IDE ask PADOS, and use the tools of MCP servers with approval
  skill      review instructions that a plan may choose         external   turn on REA or OpenMAIC
  goal       the goals of a project: list, show, write a draft      schedule   list, show, pause and resume what runs at set times
  research   the research campaigns of a project: list, show        abilities  what this PADOS can do now, and what is missing
  connectivity  how PADOS notices that the network is away: configure, show
  project | memory | context | loop | worker | factory | machine     projects, records and unattended work

Global options: --json  --debug  --help   Environment: PADOS_HOME, PADOS_DEBUG=1`;

const HEADLINES = {
  up: 'PADOS could not start.', init: 'PADOS could not be initialized.', update: 'PADOS could not be updated.',
  down: 'PADOS could not be stopped.', doctor: 'PADOS doctor could not run.',
  backup: 'PADOS could not be backed up.', restore: 'The backup could not be restored.',
  storage: 'The storage command did not finish.',
};

const COMMANDS = {
  init: { spec: init.SPEC, run: init.run },
  doctor: { spec: { booleans: ['no-device'], values: [] }, run: lifecycle.doctor },
  up: { spec: { booleans: [], values: ['timeout'] }, run: lifecycle.up },
  down: { spec: { booleans: ['unless-in-use'], values: [] }, run: lifecycle.down },
  status: { spec: { booleans: [], values: [] }, run: lifecycle.status },
  update: { spec: update.SPEC, run: update.run },
  backup: { spec: backup.BACKUP_SPEC, run: backup.backup },
  restore: { spec: backup.RESTORE_SPEC, run: backup.restore },
  storage: { spec: storage.SPEC, run: storage.run },
  version: { spec: { booleans: [], values: [] }, run: misc.version },
  uninstall: { spec: misc.UNINSTALL_SPEC, run: misc.uninstall },
  ...Object.fromEntries(CORE_GROUPS.map((name) => [name, { spec: { booleans: [], values: [] }, run: core(name), loose: true }])),
  ai: { spec: { booleans: [], values: [] }, run: ai.run, loose: true },
};

// Development-only overrides (review R-8): honoured, but never silently.
const DEV_OVERRIDES = Object.freeze(['PADOS_CLI_DEV_PYTHON', 'PADOS_CLI_DEV_APP', 'PADOS_RUNTIME_PACKAGE_DIR']);

function devOverrideWarnings(env = process.env) {
  return DEV_OVERRIDES.filter((key) => String(env[key] || '').trim())
    .map((key) => `WARNING: ${key} is set (development-only override; see docs/install/TROUBLESHOOTING.md). Unset it for normal use.`);
}

async function main(argv = process.argv.slice(2), environment = process.env) {
  const env = withInstallation(environment);
  for (const warning of devOverrideWarnings(env)) process.stderr.write(`${warning}\n`);
  const [name, ...rest] = argv;
  if (!name || name === 'help' || name === '--help' || name === '-h') {
    process.stdout.write(`${HELP}\n`);
    return 0;
  }
  if (name === '--version' || name === '-v') return main(['version', ...rest], env);
  const command = Object.hasOwn(COMMANDS, name) ? COMMANDS[name] : null; // not `constructor`
  let flags = {};
  try {
    if (!command) throw new PadosError('USAGE', { cause: `Unknown command "${name}".`, exitCode: 2 });
    const parsed = command.loose ? { flags: {}, positionals: rest } : parseArgs(rest, command.spec);
    flags = parsed.flags;
    if (flags.help) {
      process.stdout.write(`${HELP}\n`);
      return 0;
    }
    const ctx = {
      home: resolveHome(process.platform, env), flags, positionals: parsed.positionals, env, json: Boolean(flags.json),
      interactive: !flags.nonInteractive && Boolean(process.stdin.isTTY && process.stdout.isTTY),
    };
    checkPlace(ctx.home, env, { claim: name === 'init' });
    return await command.run(ctx);
  } catch (error) {
    const debug = debugEnabled(flags, env);
    const headline = (command && HEADLINES[name]) || 'PADOS could not complete the command.';
    if (flags.json) process.stdout.write(`${JSON.stringify(answerFor(error, debug), null, 2)}\n`);
    if (!flags.json || !(error instanceof PadosError)) {
      process.stderr.write(`${formatFailure(error, { headline, debug })}\n`);
    }
    return error instanceof PadosError ? error.exitCode : 1;
  }
}

module.exports = { main, COMMANDS, HELP, DEV_OVERRIDES, devOverrideWarnings };
