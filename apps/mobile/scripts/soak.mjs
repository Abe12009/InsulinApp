/**
 * Soak-runs the Jest suite to hunt an intermittent failure.
 *
 * Runs the suite N times (default 25), writes each run's FULL output to its own timestamped file
 * under a git-ignored logs directory, and stops at the first failure so the log of the failing run
 * is the last one written.
 *
 *   node scripts/soak.mjs                       # default workers
 *   node scripts/soak.mjs --runInBand           # one process, no worker pool
 *   node scripts/soak.mjs --runs=50 -- --silent # anything after -- goes to jest
 *
 * Deliberately does not change the suite or its configuration: the point is to observe, not to
 * guess at a fix.
 */
import { spawn } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const MOBILE_ROOT = dirname(dirname(fileURLToPath(import.meta.url)));

const argv = process.argv.slice(2);
const passthroughAt = argv.indexOf('--');
const ours = passthroughAt === -1 ? argv : argv.slice(0, passthroughAt);
const jestExtra = passthroughAt === -1 ? [] : argv.slice(passthroughAt + 1);

const runs = Number(ours.find((a) => a.startsWith('--runs='))?.slice('--runs='.length) ?? 25);
const runInBand = ours.includes('--runInBand');
const mode = runInBand ? 'runInBand' : 'defaultWorkers';

const stamp = (date) => date.toISOString().replace(/[:.]/g, '-');
const startedAt = new Date();
const logDir = join(MOBILE_ROOT, 'logs', `${mode}-${stamp(startedAt)}`);
mkdirSync(logDir, { recursive: true });

const jestArgs = ['jest', ...(runInBand ? ['--runInBand'] : []), ...jestExtra];

/** Resolve jest through npx so this works without a global install. */
const runOnce = () =>
  new Promise((resolve) => {
    const started = Date.now();
    const child = spawn('npx', jestArgs, {
      cwd: MOBILE_ROOT,
      shell: process.platform === 'win32',
    });
    let output = '';
    child.stdout.on('data', (chunk) => {
      output += chunk;
    });
    child.stderr.on('data', (chunk) => {
      output += chunk;
    });
    child.on('close', (code) => {
      resolve({ code, output, durationMs: Date.now() - started });
    });
  });

const summarise = (output) => {
  const line = (pattern) => output.split('\n').find((l) => pattern.test(l))?.trim() ?? '';
  const failures = output
    .split('\n')
    .filter((l) => /^\s+●/.test(l))
    .map((l) => l.trim());
  return { tests: line(/^Tests:/), suites: line(/^Test Suites:/), failures };
};

console.log(`soak: ${runs} runs, mode=${mode}`);
console.log(`soak: jest args: ${jestArgs.join(' ')}`);
console.log(`soak: logs -> ${logDir}\n`);

let failedAt = null;
const durations = [];

for (let run = 1; run <= runs; run += 1) {
  const { code, output, durationMs } = await runOnce();
  durations.push(durationMs);

  const label = String(run).padStart(2, '0');
  const logPath = join(logDir, `run-${label}-${stamp(new Date())}.log`);
  writeFileSync(
    logPath,
    [
      `# soak run ${run}/${runs}`,
      `# mode: ${mode}`,
      `# jest: npx ${jestArgs.join(' ')}`,
      `# started: ${new Date(Date.now() - durationMs).toISOString()}`,
      `# duration: ${durationMs} ms`,
      `# exit code: ${code}`,
      '',
      output,
    ].join('\n'),
    'utf8',
  );

  const { tests, suites, failures } = summarise(output);
  const seconds = (durationMs / 1000).toFixed(1);
  console.log(
    `run ${label}: exit=${code} ${seconds}s  ${tests || '(no Tests: line)'}  -> ${logPath}`,
  );

  if (code !== 0) {
    failedAt = run;
    console.log(`\nsoak: FAILED on run ${run}`);
    console.log(`  ${suites}`);
    console.log(`  ${tests}`);
    if (failures.length > 0) {
      console.log('  failing tests:');
      for (const failure of failures) console.log(`    ${failure}`);
    }
    console.log(`  full output: ${logPath}`);
    break;
  }
}

const total = durations.reduce((sum, d) => sum + d, 0);
const slowest = Math.max(...durations);
const fastest = Math.min(...durations);
console.log(
  `\nsoak: ${durations.length} run(s) in ${(total / 1000).toFixed(1)}s ` +
    `(fastest ${(fastest / 1000).toFixed(1)}s, slowest ${(slowest / 1000).toFixed(1)}s)`,
);

if (failedAt === null) {
  console.log(`soak: no failure in ${runs} runs, mode=${mode}`);
} else {
  console.log(`soak: reproduced on run ${failedAt} of ${runs}, mode=${mode}`);
}

process.exit(failedAt === null ? 0 : 1);
