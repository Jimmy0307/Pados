'use strict';
// Stops the private PostgreSQL without the runtime: `pados down` must work also when the runtime is damaged. The first process of the
// server gets what `pg_ctl stop -m fast` sends: SIGINT, on Windows as a byte in its own named pipe. Nothing is ended by force.

const fs = require('node:fs');
const net = require('node:net');
const path = require('node:path');
const { commandLineOf, isAlive, sleep } = require('./services');

const SIGINT = 2;
const SERVER = /postgres(\.exe)?"?\s+"?-d"?\s/; // pg_ctl starts it as `postgres -D <data directory>`

function lockFiles(home) {
  const folder = path.join(home, 'data', 'postgres');
  try {
    return fs.readdirSync(folder).map((name) => path.join(folder, name, 'postmaster.pid')).filter((file) => fs.existsSync(file));
  } catch {
    return []; // this installation has no private database
  }
}

const plain = (text) => String(text || '').replaceAll('\\', '/').toLowerCase();

// The process id in postmaster.pid, when the command line of that process names this data directory. A number that the system gave to
// another program, or to the server of another installation, is not ours.
function serverOf(file, lookup = commandLineOf) {
  let lines;
  try {
    lines = fs.readFileSync(file, 'utf8').split(/\r?\n/);
  } catch {
    return null;
  }
  const pid = Number(lines[0]);
  const line = plain(lookup(pid));
  return lines[1] && SERVER.test(line) && line.includes(plain(lines[1])) ? pid : null;
}

function askToStop(pid, platform = process.platform) {
  if (platform !== 'win32') {
    try { process.kill(pid, 'SIGINT'); } catch { /* it has ended */ }
    return Promise.resolve();
  }
  return new Promise((resolve) => {
    const pipe = net.connect(`\\\\.\\pipe\\pgsignal_${pid}`, () => pipe.write(Buffer.from([SIGINT])));
    pipe.setTimeout(2000, () => pipe.destroy());
    pipe.on('data', () => pipe.destroy());
    pipe.on('error', () => undefined); // it has ended, or it still starts: asked again
    pipe.on('close', resolve);
  });
}

// null: nothing ran. 'STOPPED', or 'STILL_RUNNING' at the limit.
async function stopServers(home, { lookup = commandLineOf, timeoutMs = 60000 } = {}) {
  const running = lockFiles(home).map((file) => serverOf(file, lookup)).filter((pid) => pid !== null);
  const deadline = Date.now() + timeoutMs;
  for (const pid of running) {
    while (isAlive(pid)) {
      if (Date.now() > deadline) return 'STILL_RUNNING';
      await askToStop(pid);
      await sleep(300);
    }
  }
  return running.length ? 'STOPPED' : null;
}

module.exports = { lockFiles, serverOf, stopServers };
