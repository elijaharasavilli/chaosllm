#!/usr/bin/env node
"use strict";
// npx chaosllm ...  ->  runs the Python tool "chaosllm" with the same arguments.
// Order tried: a Python that already has chaosllm, then uvx, then pipx. No shell is used.

const { spawnSync } = require("child_process");

const args = process.argv.slice(2);

function has(cmd, probe) {
  const r = spawnSync(cmd, probe, { stdio: "ignore" });
  return !r.error && r.status === 0;
}

function run(cmd, cmdArgs) {
  const r = spawnSync(cmd, cmdArgs, { stdio: "inherit" });
  if (r.error) {
    console.error(`chaosllm: could not run ${cmd}: ${r.error.message}`);
    return 127;
  }
  return r.status === null ? 1 : r.status;
}

// 1. A Python that already has chaosllm installed
const pythons = process.platform === "win32" ? ["python", "py", "python3"] : ["python3", "python"];
for (const py of pythons) {
  if (has(py, ["-c", "import chaosllm"])) {
    process.exit(run(py, ["-m", "chaosllm", ...args]));
  }
}

// 2. uv (fast, no install needed)
if (has("uvx", ["--version"])) {
  process.exit(run("uvx", ["chaosllm", ...args]));
}

// 3. pipx
if (has("pipx", ["--version"])) {
  process.exit(run("pipx", ["run", "chaosllm", ...args]));
}

// 4. Nothing found: say exactly what to do
const havePython = pythons.some((py) => has(py, ["--version"]));
console.error(
  "chaosllm is a Python tool and was not found on this computer.\n\n" +
    (havePython
      ? "Install it once with:\n  pip install chaosllm\nThen run this command again."
      : "Install Python 3.10 or newer from https://www.python.org/downloads/ first,\nthen run:\n  pip install chaosllm") +
    "\n\nTip: with uv installed (https://docs.astral.sh/uv/) 'npx chaosllm' works with no install step."
);
process.exit(127);
