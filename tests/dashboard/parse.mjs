// Parses every script as the browser would, without running it: node --experimental-vm-modules parse.mjs
import { readdirSync, readFileSync } from 'node:fs';
import { SourceTextModule } from 'node:vm';

const home = new URL('../../aidashboard/js/', import.meta.url);
const made = new Map(readdirSync(home).map((name) => [name, new SourceTextModule(readFileSync(new URL(name, home), 'utf8'), { identifier: name })]));
// Linking fails for a name that is imported and not exported
await made.get('app.js').link((wanted, from) => {
  const found = made.get(wanted.replace('./', ''));
  if (!found) throw new Error(`${from.identifier} imports ${wanted}`);
  return found;
});
const unused = [...made.values()].filter((one) => one.status === 'unlinked').map((one) => one.identifier);
if (unused.length) throw new Error(`nothing imports ${unused}`);
console.log(`${made.size} scripts parse and link`);
