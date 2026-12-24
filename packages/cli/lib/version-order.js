'use strict';
// Semantic Versioning 2.0.0 precedence, enough to refuse going back to an older version by mistake.

const FORM = /^(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$/;

function parts(version) {
  const match = FORM.exec(String(version));
  return match ? { core: match.slice(1, 4).map(Number), pre: match[4] ? match[4].split('.') : null } : null;
}

function comparePre(a, b) {
  for (let i = 0; i < Math.max(a.length, b.length); i += 1) {
    if (a[i] === undefined) return -1;
    if (b[i] === undefined) return 1;
    if (a[i] !== b[i]) {
      const [x, y] = [/^\d+$/.test(a[i]), /^\d+$/.test(b[i])];
      if (x && y) return Math.sign(Number(a[i]) - Number(b[i]));
      if (x !== y) return x ? -1 : 1;
      return a[i] < b[i] ? -1 : 1;
    }
  }
  return 0;
}

// Negative when a is older, 0 when equal or not comparable (a build without a normal version is never called older).
function compareVersions(a, b) {
  const [x, y] = [parts(a), parts(b)];
  if (!x || !y) return 0;
  for (let i = 0; i < 3; i += 1) if (x.core[i] !== y.core[i]) return Math.sign(x.core[i] - y.core[i]);
  if (!x.pre || !y.pre) return (x.pre ? 0 : 1) - (y.pre ? 0 : 1);
  return comparePre(x.pre, y.pre);
}

module.exports = { compareVersions };
