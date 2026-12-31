// Runs one exported function of the Cooking page's decision module on the JSON on stdin.
import { readFileSync } from "node:fs";
import { pathToFileURL } from "node:url";

const [modulePath, name] = process.argv.slice(2);
const cooking = await import(pathToFileURL(modulePath).href);
const result = cooking[name](...JSON.parse(readFileSync(0, "utf8")));
process.stdout.write(JSON.stringify(result));
