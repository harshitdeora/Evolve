import { statSync } from 'node:fs';
import { isAbsolute, join } from 'node:path';

// Do not search the current directory or repository-controlled PATH entries.
export function executable(name) {
  const override = process.env['EVOLVE_' + name.toUpperCase()];
  const windows = process.platform === 'win32';
  const base = process.env.ProgramFiles || 'C:/Program Files';
  const candidates = override
    ? [override]
    : windows
      ? name === 'git'
        ? [join(base, 'Git', 'cmd', 'git.exe')]
        : ['314', '313', '312', '311', '310'].map((v) => join(base, 'Python' + v, 'python.exe'))
      : ['/usr/bin', '/usr/local/bin', '/opt/homebrew/bin'].map((dir) =>
          join(dir, name === 'python' ? 'python3' : 'git'),
        );
  const file = candidates.find((p) => isAbsolute(p) && statSync(p, { throwIfNoEntry: false })?.isFile());
  if (!file) throw Error('Set EVOLVE_' + name.toUpperCase() + ' to the absolute executable path.');
  return file;
}
