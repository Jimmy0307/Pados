'use strict';
// Folders of the data that only administrators can open, because an earlier start as administrator made them. PADOS as
// administrator gives the account its right on them; PADOS without these rights names them before it uses anything.

const { PadosError } = require('./errors');
const { runPython } = require('./runtime');

const UNKNOWN_COMMAND = /invalid choice: '?private-folders/; // a runtime from before this command

function openFolders(ctx, runtime, platform = process.platform) {
  if (platform !== 'win32') return;
  let answer;
  try {
    // From the program folder: the data folder itself can be one of them.
    answer = runPython(runtime, ctx.home, ['private-folders'], { env: ctx.env, cwd: runtime.appDir });
  } catch (error) {
    if (error.details && UNKNOWN_COMMAND.test(error.details.stderr)) return;
    throw error;
  }
  if (answer.status === 0 && answer.json.ok === true) return;
  const { code, message } = answer.json;
  if (code !== 'FOLDER_OF_ADMINISTRATORS') throw new PadosError('RUNTIME_COMMAND_FAILED', { details: answer.json });
  throw new PadosError(code, { details: answer.json, cause: `PADOS ran once as administrator, and this account cannot open folders that it made then. ${message}` });
}

module.exports = { openFolders };
