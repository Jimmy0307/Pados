// The TypeScript compiler of web/ (``npm ci`` there): the plugin has no dependency of its own.
import { createRequire } from "node:module";
import { fileURLToPath } from "node:url";

export const root = fileURLToPath(new URL("..", import.meta.url));
const require = createRequire(new URL("../../../../web/package.json", import.meta.url));
export const ts = require("typescript");
export const options = {
  target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS, moduleResolution: ts.ModuleResolutionKind.Node10,
  ignoreDeprecations: "5.0", lib: ["lib.es2022.d.ts", "lib.dom.d.ts"], strict: true, noUnusedLocals: true, noUnusedParameters: true,
  types: [], noEmit: true,
};
