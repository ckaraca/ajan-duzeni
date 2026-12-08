// Dosya tanıtıcıları kısıtlı ortamlarda da stdin/çıktıyı deterministik taşır.
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { spawnSync as spawn } from 'node:child_process';
export function spawnSync(command, args, options = {}) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'skill-stdio-'));
  const files = ['in', 'out', 'err'].map(name => path.join(dir, name));
  fs.writeFileSync(files[0], options.input ?? '');
  const fds = [fs.openSync(files[0], 'r'), fs.openSync(files[1], 'w'), fs.openSync(files[2], 'w')];
  try {
    const { input, ...rest } = options;
    const result = spawn(command, args, { ...rest, timeout: 10000, stdio: fds });
    return { ...result, stdout: fs.readFileSync(files[1], 'utf8'), stderr: fs.readFileSync(files[2], 'utf8') };
  } finally {
    for (const fd of fds) fs.closeSync(fd);
    fs.rmSync(dir, { recursive: true, force: true });
  }
}
