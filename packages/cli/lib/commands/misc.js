'use strict';
// pados version, pados uninstall (application-only, dry-run by default) and reserved stub commands.

const fs = require('node:fs');
const path = require('node:path');
const { PadosError } = require('../errors');
const { removeTree } = require('../files');
const { layout } = require('../home');
const { cliPackage, platformKey, resolveRuntimePackage } = require('../platform');
const { activeRuntime, readCurrent, runPython } = require('../runtime');
const { withLifecycle } = require('../lifecycle-lock');
const { isHomeOfPados, programFiles } = require('../own-files');
const { interrupted } = require('../recovery');
const services = require('../services');
const { write } = require('../output');

async function version(ctx) {
  const result = { cli: cliPackage().version, platform: platformKey(), node: process.version };
  try {
    const pkg = resolveRuntimePackage({ env: ctx.env });
    result.runtime_package = { name: pkg.name, version: pkg.version };
  } catch (error) {
    result.runtime_package = { error: error.code || 'UNKNOWN' };
  }
  const current = readCurrent(ctx.home);
  result.installed_runtime = current ? { active: current.version, previous: current.previous } : null;
  try {
    const runtime = activeRuntime(ctx.home, ctx.env);
    const report = runPython(runtime, ctx.home, ['version'], { env: ctx.env, timeoutMs: 60000 }).json;
    result.pados = report.versions;
  } catch {
    result.pados = null;
  }
  if (ctx.json) write(JSON.stringify(result, null, 2));
  else {
    write(`@pados-ai/cli ${result.cli} (${result.platform}, node ${result.node})`);
    write(`runtime package: ${result.runtime_package.version || result.runtime_package.error}`);
    write(`active runtime:  ${current ? current.version : 'not installed (run pados init)'}`);
    if (result.pados) write(`PADOS ${result.pados.product.version} (${result.pados.product.channel})`);
  }
  return 0;
}

function sizeOf(target) {
  if (!fs.existsSync(target)) return 0;
  const stats = fs.lstatSync(target);
  if (!stats.isDirectory()) return stats.size;
  return fs.readdirSync(target).reduce((sum, name) => sum + sizeOf(path.join(target, name)), 0);
}

// Application-only removal deletes runtimes, cache and service state, as far as PADOS made them (own-files.js); it keeps
// config/, data/, logs/ and every database. Removing PADOS data is NOT performed by this CLI (expired files: pados storage cleanup;
// databases belong to the operator); --all-data prints that plan only.
// Earlier release candidates let Core write artifacts, identity and model connections into the program directory.
function ownerFilesInRuntime(home) {
  const root = layout(home).runtime;
  if (!fs.existsSync(root)) return [];
  return fs.readdirSync(root).map((version) => path.join(root, version, 'app', 'runtime')).filter((folder) => fs.existsSync(folder));
}

function uninstallPlan(home, { allData = false } = {}) {
  const paths = layout(home);
  const { own, others } = programFiles(home);
  const remove = own.map((p) => ({ path: p, bytes: sizeOf(p) }));
  const keep = [paths.config, paths.data, paths.logs].filter((p) => fs.existsSync(p));
  const plan = {
    mode: allData ? 'ALL_DATA_PLAN_ONLY' : 'APPLICATION_ONLY', home, remove, keep, not_made_by_pados: others,
    databases: 'never dropped by the CLI (operator-owned PostgreSQL databases)',
    npm: 'npm uninstall -g @pados-ai/cli',
  };
  if (allData) {
    plan.all_data_steps = [
      'pados down',
      'back up: pg_dump each PADOS database and copy PADOS_HOME/data and PADOS_HOME/config',
      'this ends the history, decisions and evidence for good: PADOS has no command for it',
      'drop the PADOS databases yourself (DROP DATABASE ...) after verifying the backup',
      others.length || !isHomeOfPados(home)
        ? `look through ${home} and remove only what belongs to PADOS: it also holds files that PADOS did not make` : `remove ${home} manually`,
      'npm uninstall -g @pados-ai/cli',
    ];
  }
  return plan;
}

async function uninstall(ctx) {
  return ctx.flags.apply ? withLifecycle(ctx, 'uninstall', () => remove(ctx), { create: isHomeOfPados(ctx.home) }) : remove(ctx);
}

// A folder of the program that holds nothing any more.
function removeEmptied(home) {
  const { runtime, cache, state } = layout(home);
  for (const folder of [runtime, cache, state]) {
    const stats = fs.lstatSync(folder, { throwIfNoEntry: false });
    if (stats && stats.isDirectory() && !fs.readdirSync(folder).length) fs.rmdirSync(folder);
  }
}

async function remove(ctx) {
  const plan = uninstallPlan(ctx.home, { allData: Boolean(ctx.flags.allData) });
  const apply = Boolean(ctx.flags.apply) && !ctx.flags.allData;
  if (apply) {
    const state = services.readState(ctx.home);
    if (state && services.isOwned(state)) throw new PadosError('SERVICES_RUNNING');
    if (interrupted(ctx.home)) throw new PadosError('UPDATE_NOT_FINISHED');
    const left = ownerFilesInRuntime(ctx.home);
    if (left.length) throw new PadosError('OWNER_FILES_IN_RUNTIME', { cause: `Your files are still in the program directory: ${left.join(', ')}` });
    for (const item of plan.remove) removeTree(item.path);
    removeEmptied(ctx.home);
    plan.applied = true;
  } else {
    plan.applied = false;
  }
  if (ctx.json) write(JSON.stringify(plan, null, 2));
  else {
    write(plan.mode === 'APPLICATION_ONLY'
      ? `${plan.applied ? 'Removed' : 'Would remove'} (application only):`
      : 'Removing all PADOS data is not automated. Plan:');
    for (const item of plan.remove) write(`  - ${item.path} (${item.bytes} bytes)`);
    write('Kept (your data and configuration):');
    for (const item of plan.keep) write(`  + ${item}`);
    if (plan.not_made_by_pados.length) write('Kept, because it was not made by PADOS / 不是 PADOS 建立的，因此保留：');
    for (const item of plan.not_made_by_pados) write(`  + ${item}`);
    write(`Databases: ${plan.databases}`);
    if (plan.all_data_steps) plan.all_data_steps.forEach((step, i) => write(`  ${i + 1}. ${step}`));
    if (!plan.applied && plan.mode === 'APPLICATION_ONLY') write('Dry run. Apply with: pados uninstall --apply');
    write(`Then remove the CLI: ${plan.npm}`);
  }
  return 0;
}

module.exports = { version, uninstall, uninstallPlan, UNINSTALL_SPEC: { booleans: ['apply', 'all-data'], values: [] } };
