import { join } from "node:path";
import { options, root, ts } from "./compiler.mjs";

const program = ts.createProgram([join(root, "src/obsidian.d.ts"), join(root, "src/main.ts")], options);
const problems = ts.getPreEmitDiagnostics(program);
if (problems.length > 0) {
  console.error(ts.formatDiagnostics(problems, { getCanonicalFileName: (name) => name, getCurrentDirectory: () => root, getNewLine: () => "\n" }));
  process.exit(1);
}
console.log("plugin typecheck passed");
