// dist/main.js is what Obsidian loads: one CommonJS file whose export is the plugin class. ``--check`` compares the
// committed file with the source instead of writing it.
import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { root, ts } from "./compiler.mjs";

const { outputText } = ts.transpileModule(readFileSync(join(root, "src/main.ts"), "utf8").replaceAll("\r\n", "\n"),
  { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, newLine: ts.NewLineKind.LineFeed } });
const styles = ".pados-form{display:grid;gap:12px}.pados-form label{display:grid;gap:4px}.pados-hidden-text{-webkit-text-security:disc}"
  + ".pados-choice{display:block;margin:6px 0;width:100%}.pados-decision{border-top:1px solid var(--background-modifier-border);padding:8px 0}"
  + ".pados-decision code{display:block;overflow-wrap:anywhere;user-select:all}\n";
const main = join(root, "dist/main.js");
if (process.argv.includes("--check")) {
  if (readFileSync(main, "utf8").replaceAll("\r\n", "\n") !== outputText) throw new Error("dist/main.js is not the build of src/main.ts");
  console.log("plugin build is current");
} else {
  mkdirSync(join(root, "dist"), { recursive: true });
  writeFileSync(main, outputText, "utf8");
  writeFileSync(join(root, "dist/styles.css"), styles, "utf8");
  copyFileSync(join(root, "manifest.json"), join(root, "dist/manifest.json"));
  console.log("plugin build passed");
}
