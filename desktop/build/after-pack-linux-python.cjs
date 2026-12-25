"use strict";

/**
 * Linux: make the bundled CPython runtime the one electron-builder ships.
 *
 * extraResources is copied before this hook, but its filter (and the archiver
 * behind it) is the wrong place to guarantee a working interpreter: a skipped
 * directory, a rewritten symlink, or a lost executable bit all produce an app
 * that starts and then cannot spawn the backend. So the runtime is copied here
 * as a whole, then verified exactly the way the launcher will use it, and the
 * build fails with the real path/reason if anything is missing.
 */

const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");

const SITE_PACKAGES = "site-packages";

function hasEncodings(stdlib) {
  const base = path.join(stdlib, "encodings");
  if (fs.existsSync(path.join(base, "__init__.py"))) return true;
  if (fs.existsSync(path.join(base, "__init__.pyc"))) return true;
  try {
    return fs
      .readdirSync(path.join(base, "__pycache__"))
      .some((name) => /^__init__\..*\.pyc$/.test(name));
  } catch {
    return false;
  }
}

/** pythonX.Y directory under prefix/lib or prefix/lib64, or "" */
function findStdlib(prefix) {
  for (const libName of ["lib", "lib64"]) {
    let names;
    try {
      names = fs.readdirSync(path.join(prefix, libName));
    } catch {
      continue;
    }
    for (const name of names) {
      if (!/^python\d+\.\d+$/.test(name)) continue;
      const stdlib = path.join(prefix, libName, name);
      if (hasEncodings(stdlib)) return stdlib;
    }
  }
  return "";
}

/** Interpreter candidates, same order as desktop/main.mjs. */
function findInterpreter(prefix) {
  const bin = path.join(prefix, "bin");
  let names = [];
  try {
    names = fs.readdirSync(bin);
  } catch {
    return [];
  }
  const ordered = [];
  for (const name of ["python3", "python"]) {
    if (names.includes(name)) ordered.push(path.join(bin, name));
  }
  for (const name of names.filter((n) => /^python3\.\d+$/.test(n)).sort()) {
    ordered.push(path.join(bin, name));
  }
  return ordered;
}

function smokeImport(python, prefix, stdlib) {
  const env = { ...process.env };
  env.PYTHONHOME = prefix;
  env.PYTHONPATH = [
    stdlib,
    path.join(stdlib, "lib-dynload"),
    path.join(stdlib, SITE_PACKAGES),
  ].join(path.delimiter);
  env.PYTHONUTF8 = "1";
  env.PYTHONIOENCODING = "utf-8";
  env.PYTHONDONTWRITEBYTECODE = "1";
  env.PYTHONNOUSERSITE = "1";
  delete env.VIRTUAL_ENV;
  try {
    execFileSync(
      python,
      ["-c", "import encodings, fastapi, pydantic_core"],
      {
        cwd: prefix,
        env,
        timeout: 120000,
        windowsHide: true,
        stdio: ["ignore", "pipe", "pipe"],
      },
    );
    return "";
  } catch (e) {
    const stderr = e?.stderr ? String(e.stderr).trim() : "";
    const status = typeof e?.status === "number" ? `exit ${e.status}` : "";
    const signal = e?.signal ? `signal ${e.signal}` : "";
    const message = String(e?.message || e || "").trim();
    return [stderr, message, status, signal].filter(Boolean).join("\n");
  }
}

function verifyRuntime(pythonRoot) {
  const prefix = fs.realpathSync(pythonRoot);
  const interpreters = findInterpreter(prefix);
  if (!interpreters.length) {
    throw new Error(
      `bundled CPython interpreter missing after copy: ${prefix}/bin/python3`,
    );
  }
  const stdlib = findStdlib(prefix);
  if (!stdlib) {
    throw new Error(
      `bundled CPython stdlib missing after copy: ${prefix}/lib/python3.*/encodings`,
    );
  }
  const site = path.join(stdlib, SITE_PACKAGES);
  if (!fs.existsSync(path.join(site, "fastapi", "__init__.py"))) {
    throw new Error(`bundled CPython is missing FastAPI: ${site}/fastapi`);
  }
  if (!fs.existsSync(path.join(site, "pydantic_core"))) {
    throw new Error(`bundled CPython is missing pydantic_core: ${site}/pydantic_core`);
  }
  if (!fs.existsSync(path.join(stdlib, "lib-dynload"))) {
    throw new Error(`bundled CPython native modules missing: ${stdlib}/lib-dynload`);
  }
  // Try every candidate the launcher would try, so a stale bin/python3 does not
  // fail a build whose bin/python3.12 works.
  const failures = [];
  for (const python of interpreters) {
    try {
      fs.chmodSync(python, 0o755);
    } catch (e) {
      failures.push(`${python}: cannot mark executable: ${e.message}`);
      continue;
    }
    const failure = smokeImport(python, prefix, stdlib);
    if (!failure) {
      console.log(
        `[afterPack] CPython runtime ok: ${python} (${path.basename(stdlib)})`,
      );
      return;
    }
    failures.push(`${python}:\n${failure}`);
  }
  const hint = /permission denied|not permitted|SIGSYS/i.test(failures.join("\n"))
    ? "\n银河麒麟 kysec 可能阻止执行构建目录；可先允许该目录，例如：" +
      "\n  sudo kysec_set -r -n exectl -v verified <build/install dir>"
    : "";
  throw new Error(
    `bundled CPython cannot import FastAPI/Pydantic from ${prefix}:\n` +
      `${failures.join("\n\n")}${hint}`,
  );
}

module.exports = async function afterPackLinuxPython(context) {
  if (context.electronPlatformName !== "linux") return;
  const packager = context.packager;
  const projectDir = packager.projectDir || packager.info.projectDir;
  const src = path.resolve(projectDir, "../packaging/kylin/payload/python");
  const dest = path.join(context.appOutDir, "resources", "sidekick", "python");
  if (!fs.existsSync(path.join(src, "bin"))) {
    throw new Error(`bundled CPython payload missing: ${src}`);
  }
  fs.rmSync(dest, { recursive: true, force: true });
  fs.mkdirSync(path.dirname(dest), { recursive: true });
  fs.cpSync(src, dest, { recursive: true, dereference: true });
  verifyRuntime(dest);
};
