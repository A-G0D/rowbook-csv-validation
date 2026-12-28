#!/usr/bin/env node
// SPDX-License-Identifier: MIT
// Copyright (c) 2026 Project contributors
//
// rowbook - deterministic batch validate/compare CLI around engine.cjs.
// Node 22+, no dependencies. See CLI.md.
'use strict';

const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');

const TOOL = Object.freeze({ name: 'rowbook', version: '1.0.0' });
const REPORT_FORMAT = 'rowbook-report/1';
const REPORT_READ_MAX = 32 * 1024 * 1024;
const SMALL_TEXT_MAX = 64 * 1024;
const MANIFEST_MAX = 1024 * 1024;
const MAX_JOBS = 1000;
const NAME_RE = /^[A-Za-z0-9_][A-Za-z0-9._-]{0,150}$/;
const JOB_NAME_RE = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const TMP_RE = /^\.([A-Za-z0-9_][A-Za-z0-9._-]{0,150})\.rb-(\d{1,10})-([0-9a-f]{16})\.tmp$/;

const EXIT = Object.freeze({
  OK: 0, FAIL: 1, USAGE: 2, INPUT: 3, IO: 4, CONFLICT: 5, CORRUPT: 6, INTERNAL: 7, BATCH: 8
});

class CliError extends Error {
  constructor(exit, code, message) {
    super(message);
    this.name = 'CliError';
    this.exit = exit;
    this.code = code;
  }
}

const usage = (msg) => new CliError(EXIT.USAGE, 'USAGE', msg);
const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);

const HELP = `rowbook ${TOOL.version}
usage:
  rowbook compare  BASE.csv REV.csv --key NAME [--numeric NAME] [--migration FILE]
                   [--confirm-migration] [--expect-pin TEXT | --expect-pin-file FILE]
                   [--include-samples] [--max-bytes N] [--out REPORT.json]
  rowbook validate FILE.csv --key NAME [--numeric NAME]
                   [--expect-pin TEXT | --expect-pin-file FILE]
                   [--include-samples] [--max-bytes N] [--out REPORT.json]
  rowbook batch MANIFEST.json --out-dir DIR [--max-bytes N]
  rowbook verify-pin REPORT.json (--expect-pin TEXT | --expect-pin-file FILE)
  rowbook inspect REPORT.json
  rowbook recover DIR [--apply] [--min-age SECONDS]
exit codes: 0 ok, 1 refused by engine/pin, 2 usage, 3 input rejected, 4 I/O,
            5 report conflict, 6 report corrupt, 7 internal, 8 batch had failures
`;

// ---------------------------------------------------------------- utilities

function sha256(buf) { return crypto.createHash('sha256').update(buf).digest('hex'); }

// Canonical form: recursively sorted keys, undefined dropped, null-prototype objects
// (so a "__proto__" key stays an ordinary own key).
function canon(v) {
  if (v === null || typeof v === 'boolean' || typeof v === 'string') return v;
  if (typeof v === 'number') {
    if (!Number.isFinite(v)) throw new TypeError('non-finite number in report');
    return v;
  }
  if (Array.isArray(v)) return v.map(canon);
  if (typeof v === 'object') {
    const o = Object.create(null);
    for (const k of Object.keys(v).sort()) {
      if (v[k] !== undefined) o[k] = canon(v[k]);
    }
    return o;
  }
  throw new TypeError('unserializable value in report');
}

function printJson(obj) { process.stdout.write(JSON.stringify(canon(obj)) + '\n'); }

function ioError(e, what) {
  return new CliError(EXIT.IO, 'IO_' + ((e && e.code) || 'ERROR'), what + ': ' + ((e && e.code) || (e && e.message)));
}

function decodeUtf8(buf, what) {
  try { return new TextDecoder('utf-8', { fatal: true }).decode(buf); }
  catch { throw new CliError(EXIT.INPUT, 'INPUT_ENCODING', what + ' is not valid UTF-8'); }
}

let engineCache = null;
function engine() {
  if (!engineCache) {
    try { engineCache = require(path.join(__dirname, 'engine.cjs')); }
    catch (e) {
      throw new CliError(EXIT.INTERNAL, 'ENGINE_LOAD',
        'cannot load engine.cjs (is the core injected?): ' + (e && e.message));
    }
  }
  return engineCache;
}

// ----------------------------------------------------------- argument parsing

function parseArgs(argv, spec) {
  const opts = {};
  const pos = [];
  for (let i = 0; i < argv.length; i++) {
    const a = argv[i];
    if (a === '--') { pos.push(...argv.slice(i + 1)); break; }
    if (a.startsWith('--')) {
      const eq = a.indexOf('=');
      const name = eq > 0 ? a.slice(2, eq) : a.slice(2);
      if (!Object.hasOwn(spec.flags, name)) throw usage('unknown option --' + name);
      if (Object.hasOwn(opts, name)) throw usage('duplicate option --' + name);
      if (spec.flags[name] === 'bool') {
        if (eq > 0) throw usage('option --' + name + ' takes no value');
        opts[name] = true;
      } else if (eq > 0) {
        opts[name] = a.slice(eq + 1);
      } else {
        i++;
        if (i >= argv.length) throw usage('option --' + name + ' needs a value');
        opts[name] = argv[i];
      }
    } else {
      pos.push(a);
    }
  }
  if (pos.length !== spec.positional) {
    throw usage('expected ' + spec.positional + ' positional argument(s), got ' + pos.length);
  }
  return { opts, pos };
}

function parsePosInt(s, what) {
  if (!/^[1-9][0-9]{0,15}$/.test(s)) throw usage(what + ' must be a positive integer');
  return Number(s);
}

// ------------------------------------------------------ bounded safe ingestion

// Reads a regular file without following a final-component symlink, never opening
// FIFOs/devices (lstat first, O_NONBLOCK as a second guard), checking the size
// limit BEFORE allocating, and verifying the opened file is the one that was checked.
function readRegular(file, maxBytes, kind) {
  let st;
  try { st = fs.lstatSync(file, { bigint: true }); }
  catch (e) { throw new CliError(EXIT.INPUT, 'INPUT_STAT', kind + ': cannot stat (' + (e.code || e.message) + ')'); }
  if (st.isSymbolicLink()) throw new CliError(EXIT.INPUT, 'INPUT_SYMLINK', kind + ': symlinks are refused');
  if (!st.isFile()) throw new CliError(EXIT.INPUT, 'INPUT_NOT_REGULAR', kind + ': not a regular file');
  if (st.size > BigInt(maxBytes)) {
    throw new CliError(EXIT.INPUT, 'INPUT_TOO_LARGE', kind + ': ' + st.size + ' bytes exceeds limit ' + maxBytes);
  }
  const flags = fs.constants.O_RDONLY | (fs.constants.O_NOFOLLOW || 0) | (fs.constants.O_NONBLOCK || 0);
  let fd;
  try { fd = fs.openSync(file, flags); }
  catch (e) {
    const code = e.code === 'ELOOP' ? 'INPUT_SYMLINK' : 'INPUT_OPEN';
    throw new CliError(EXIT.INPUT, code, kind + ': cannot open (' + (e.code || e.message) + ')');
  }
  try {
    const fst = fs.fstatSync(fd, { bigint: true });
    if (!fst.isFile() || fst.dev !== st.dev || fst.ino !== st.ino) {
      throw new CliError(EXIT.INPUT, 'INPUT_CHANGED', kind + ': file changed while opening');
    }
    if (fst.size > BigInt(maxBytes)) {
      throw new CliError(EXIT.INPUT, 'INPUT_TOO_LARGE', kind + ': exceeds limit ' + maxBytes);
    }
    const size = Number(fst.size);
    const buf = Buffer.allocUnsafe(size);
    let off = 0;
    while (off < size) {
      const n = fs.readSync(fd, buf, off, size - off, null);
      if (n === 0) break;
      off += n;
    }
    if (off !== size) throw new CliError(EXIT.INPUT, 'INPUT_CHANGED', kind + ': file shrank while reading');
    const probe = Buffer.allocUnsafe(1);
    if (fs.readSync(fd, probe, 0, 1, null) > 0) {
      throw new CliError(EXIT.INPUT, 'INPUT_CHANGED', kind + ': file grew while reading');
    }
    return buf;
  } finally {
    try { fs.closeSync(fd); } catch { /* ignore */ }
  }
}

function readSmallText(file, max, kind) {
  return decodeUtf8(readRegular(file, max, kind), kind);
}

function readPinFile(file) {
  return readSmallText(file, SMALL_TEXT_MAX, 'pin file').replace(/\r?\n$/, '');
}

// ------------------------------------------------------------ report format

function buildReport(body) {
  const bodySha256 = sha256(Buffer.from(JSON.stringify(canon(body)), 'utf8'));
  const doc = { format: REPORT_FORMAT, body, integrity: { algorithm: 'sha256', bodySha256 } };
  return Buffer.from(JSON.stringify(canon(doc), null, 2) + '\n', 'utf8');
}

function parseReport(bytes) {
  let doc;
  try { doc = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(bytes)); }
  catch { throw new CliError(EXIT.CORRUPT, 'REPORT_UNPARSEABLE', 'report is not valid UTF-8 JSON'); }
  if (!isObj(doc) || doc.format !== REPORT_FORMAT || !isObj(doc.body) || !isObj(doc.integrity) ||
      doc.integrity.algorithm !== 'sha256' || typeof doc.integrity.bodySha256 !== 'string') {
    throw new CliError(EXIT.CORRUPT, 'REPORT_FORMAT', 'not a ' + REPORT_FORMAT + ' document');
  }
  const h = sha256(Buffer.from(JSON.stringify(canon(doc.body)), 'utf8'));
  if (h !== doc.integrity.bodySha256) {
    throw new CliError(EXIT.CORRUPT, 'REPORT_INTEGRITY', 'report body does not match its integrity hash');
  }
  if (typeof doc.body.pin !== 'string' || doc.body.pin === '') {
    throw new CliError(EXIT.CORRUPT, 'REPORT_FORMAT', 'report has no pin');
  }
  return doc;
}

function loadReportFile(file) {
  return parseReport(readRegular(file, REPORT_READ_MAX, 'report'));
}

// ------------------------------------------------------- atomic create-only save

function writeAll(fd, buf) {
  let off = 0;
  while (off < buf.length) off += fs.writeSync(fd, buf, off, buf.length - off);
}

function unlinkQuiet(p) { try { fs.unlinkSync(p); } catch { /* ignore */ } }
function closeQuiet(fd) { try { fs.closeSync(fd); } catch { /* ignore */ } }

// fsync a directory where the platform supports it; unsupported platforms return false.
function fsyncDir(dir) {
  let fd;
  try { fd = fs.openSync(dir, fs.constants.O_RDONLY); } catch { return false; }
  try { fs.fsyncSync(fd); return true; }
  catch (e) {
    if (['EINVAL', 'ENOTSUP', 'EPERM', 'EISDIR', 'EBADF'].includes(e.code)) return false;
    throw e;
  } finally { closeQuiet(fd); }
}

function fsyncFile(fd) {
  try { fs.fsyncSync(fd); }
  catch (e) { if (e.code !== 'EINVAL' && e.code !== 'ENOTSUP') throw e; }
}

// null if absent; {status:'identical'} or {status:'conflict', reason} otherwise.
function classifyExisting(finalPath, bytes) {
  let st;
  try { st = fs.lstatSync(finalPath); }
  catch (e) {
    if (e.code === 'ENOENT') return null;
    throw ioError(e, 'stat existing report');
  }
  if (!st.isFile()) return { status: 'conflict', reason: 'existing path is not a regular file' };
  if (st.size !== bytes.length) return { status: 'conflict', reason: 'existing report differs (size)' };
  let cur;
  try { cur = readRegular(finalPath, bytes.length, 'existing report'); }
  catch (e) {
    if (e instanceof CliError) return { status: 'conflict', reason: 'existing report unreadable: ' + e.code };
    throw e;
  }
  return cur.equals(bytes)
    ? { status: 'identical' }
    : { status: 'conflict', reason: 'existing report differs (content)' };
}

// Create-only publish: temp (same dir, wx) -> write -> fsync -> hard link to the final
// name (fails with EEXIST instead of overwriting) -> remove our own temp. Nothing is
// ever renamed over, truncated, or deleted except the temp this call created.
function publishCreateOnly(finalPath, bytes) {
  const dir = path.dirname(finalPath);
  const base = path.basename(finalPath);
  if (!NAME_RE.test(base)) {
    throw new CliError(EXIT.USAGE, 'BAD_OUT_NAME', 'report file name must match ' + NAME_RE + ' (got "' + base + '")');
  }
  let ds;
  try { ds = fs.statSync(dir); }
  catch (e) { throw new CliError(EXIT.IO, 'OUT_DIR', 'output directory not accessible: ' + (e.code || e.message)); }
  if (!ds.isDirectory()) throw new CliError(EXIT.IO, 'OUT_DIR', 'output directory is not a directory');

  const pre = classifyExisting(finalPath, bytes);
  if (pre) return pre;

  const tmp = path.join(dir, '.' + base + '.rb-' + process.pid + '-' + crypto.randomBytes(8).toString('hex') + '.tmp');
  let fd;
  try { fd = fs.openSync(tmp, 'wx', 0o644); }
  catch (e) { throw ioError(e, 'create temp file'); }
  try {
    writeAll(fd, bytes);
    fsyncFile(fd);
  } catch (e) {
    closeQuiet(fd); unlinkQuiet(tmp);
    throw ioError(e, 'write temp file');
  }
  try { fs.closeSync(fd); }
  catch (e) { unlinkQuiet(tmp); throw ioError(e, 'close temp file'); }

  try { fs.linkSync(tmp, finalPath); }
  catch (e) {
    unlinkQuiet(tmp);
    if (e.code === 'EEXIST') {
      const c = classifyExisting(finalPath, bytes);
      if (c) return c;
    }
    throw ioError(e, 'publish by hard link (no overwrite fallback is attempted)');
  }
  const out = { status: 'created' };
  try {
    fsyncDir(dir);
    fs.unlinkSync(tmp);
    fsyncDir(dir);
  } catch (e) {
    out.warning = 'published, but temp cleanup/directory sync failed (' + (e.code || e.message) + '); run recover';
  }
  return out;
}

// -------------------------------------------------------------------- recovery

function pidAlive(pid) {
  if (!Number.isSafeInteger(pid) || pid <= 0) return false;
  try { process.kill(pid, 0); return true; }
  catch (e) { return e.code === 'EPERM'; }
}

function unlinkIfSame(p, before) {
  try {
    const now = fs.lstatSync(p);
    if (!now.isFile() || now.ino !== before.ino || now.dev !== before.dev) return false;
    fs.unlinkSync(p);
    return true;
  } catch { return false; }
}

// Only touches files whose names match TMP_RE exactly, are regular files, are old
// enough, and whose writer pid is gone. Everything else in the directory is ignored.
function recoverDir(dirArg, apply, minAgeSec) {
  const dir = path.resolve(dirArg);
  let ds;
  try { ds = fs.statSync(dir); }
  catch (e) { throw new CliError(EXIT.IO, 'RECOVER_DIR', 'cannot access directory: ' + (e.code || e.message)); }
  if (!ds.isDirectory()) throw new CliError(EXIT.IO, 'RECOVER_DIR', 'not a directory');
  let names;
  try { names = fs.readdirSync(dir); }
  catch (e) { throw ioError(e, 'list directory'); }
  names.sort();

  const results = [];
  let conflicts = 0;
  for (const name of names) {
    const m = TMP_RE.exec(name);
    if (!m) continue;
    const tmp = path.join(dir, name);
    const finalName = m[1];
    const finalPath = path.join(dir, finalName);
    const pid = Number(m[2]);
    const r = { temp: name, final: finalName, action: '', applied: false };
    results.push(r);

    let lst;
    try { lst = fs.lstatSync(tmp); } catch { r.action = 'skip-vanished'; continue; }
    if (!lst.isFile()) { r.action = 'skip-nonregular'; continue; }
    if ((Date.now() - lst.mtimeMs) / 1000 < minAgeSec) { r.action = 'skip-too-recent'; continue; }
    if (pidAlive(pid)) { r.action = 'skip-writer-alive'; continue; }

    let bytes = null;
    let valid = false;
    try { bytes = readRegular(tmp, REPORT_READ_MAX, 'temp file'); parseReport(bytes); valid = true; }
    catch (e) { if (!(e instanceof CliError)) throw e; }

    if (!valid) {
      r.action = 'discard-partial';
      if (apply) r.applied = unlinkIfSame(tmp, lst);
      continue;
    }

    let cls = classifyExisting(finalPath, bytes);
    if (cls === null) {
      if (!apply) { r.action = 'roll-forward'; continue; }
      try {
        fs.linkSync(tmp, finalPath);
        r.action = 'roll-forward';
        fsyncDir(dir);
        r.applied = unlinkIfSame(tmp, lst);
        fsyncDir(dir);
        continue;
      } catch (e) {
        if (e.code !== 'EEXIST') throw ioError(e, 'roll-forward link');
        cls = classifyExisting(finalPath, bytes);
      }
    }
    if (!cls) { r.action = 'skip-raced'; continue; }
    if (cls.status === 'identical') {
      r.action = 'remove-redundant';
      if (apply) { r.applied = unlinkIfSame(tmp, lst); fsyncDir(dir); }
    } else {
      r.action = 'conflict';
      r.reason = cls.reason;
      conflicts++;
    }
  }
  return { results, conflicts };
}

// -------------------------------------------------------------- job execution

async function executeJob(job) {
  const eng = engine();
  const lim = eng.LIM;
  const maxBytes = job.maxBytes == null ? lim.bytes : job.maxBytes;
  if (maxBytes > lim.bytes) throw usage('--max-bytes cannot exceed the engine limit ' + lim.bytes);

  const baseBuf = readRegular(job.base, maxBytes, 'base');
  const revBuf = job.op === 'compare' ? readRegular(job.rev, maxBytes, 'revision') : null;

  let migBuf = null;
  let migText = '';
  if (job.migration) {
    migBuf = readRegular(job.migration, SMALL_TEXT_MAX, 'migration');
    migText = decodeUtf8(migBuf, 'migration');
  }
  let expected = null;
  if (job.expectPin != null) expected = job.expectPin;
  else if (job.expectPinFile) expected = readPinFile(job.expectPinFile);

  let res;
  try {
    res = await eng.run({
      op: job.op, base: baseBuf, rev: revBuf, key: job.key, numeric: job.numeric || '',
      migrationText: migText, confirmMigration: job.confirmMigration === true,
      expectedPin: expected, includeSamples: job.includeSamples === true
    });
  } catch (e) {
    if (eng.isEngineError(e)) throw new CliError(EXIT.FAIL, e.code || 'ENGINE_REJECTED', e.message);
    throw e;
  }

  const input = (name, buf) => ({ name: path.basename(name), bytes: buf.length, sha256: sha256(buf) });
  const body = {
    op: job.op,
    status: 'ok',
    summary: res.summary,
    pin: res.pin,
    pinCheck: res.pinCheck,
    data: res.data,
    contract: res.contract,
    provenance: {
      tool: { name: TOOL.name, version: TOOL.version },
      reportFormat: REPORT_FORMAT,
      engine: res.engine,
      inputs: {
        base: input(job.base, baseBuf),
        rev: revBuf ? input(job.rev, revBuf) : null,
        migration: migBuf ? input(job.migration, migBuf) : null
      },
      options: {
        key: job.key,
        numeric: job.numeric || '',
        confirmMigration: job.confirmMigration === true,
        includeSamples: job.includeSamples === true,
        expectedPinSupplied: expected !== null
      }
    }
  };
  if (job.includeSamples === true) body.samples = res.samples;
  return { bytes: buildReport(body), body };
}

function saveOrThrow(outPath, bytes) {
  const res = publishCreateOnly(outPath, bytes);
  if (res.status === 'conflict') {
    throw new CliError(EXIT.CONFLICT, 'REPORT_CONFLICT',
      'refusing to overwrite ' + path.basename(outPath) + ': ' + res.reason);
  }
  return res;
}

// ------------------------------------------------------------------- commands

async function cmdRun(op, argv) {
  const spec = {
    flags: {
      key: 'value', numeric: 'value', out: 'value', migration: 'value', 'confirm-migration': 'bool',
      'expect-pin': 'value', 'expect-pin-file': 'value', 'include-samples': 'bool', 'max-bytes': 'value'
    },
    positional: op === 'compare' ? 2 : 1
  };
  const { opts, pos } = parseArgs(argv, spec);
  if (!opts.key) throw usage('--key is required');
  if (opts['expect-pin'] !== undefined && opts['expect-pin-file'] !== undefined) {
    throw usage('use only one of --expect-pin and --expect-pin-file');
  }
  if (op === 'validate' && (opts.migration !== undefined || opts['confirm-migration'])) {
    throw usage('validate compares a file with itself; --migration/--confirm-migration do not apply');
  }
  const job = {
    op,
    base: path.resolve(pos[0]),
    rev: op === 'compare' ? path.resolve(pos[1]) : null,
    key: opts.key,
    numeric: opts.numeric || '',
    migration: opts.migration ? path.resolve(opts.migration) : null,
    confirmMigration: opts['confirm-migration'] === true,
    expectPin: opts['expect-pin'] !== undefined ? opts['expect-pin'] : null,
    expectPinFile: opts['expect-pin-file'] ? path.resolve(opts['expect-pin-file']) : null,
    includeSamples: opts['include-samples'] === true,
    maxBytes: opts['max-bytes'] !== undefined ? parsePosInt(opts['max-bytes'], '--max-bytes') : null
  };
  if (opts.out !== undefined && opts.out === '') throw usage('--out must not be empty');

  const { bytes, body } = await executeJob(job);
  if (opts.out === undefined) {
    process.stdout.write(bytes);
    return EXIT.OK;
  }
  const saved = saveOrThrow(path.resolve(opts.out), bytes);
  const out = {
    ok: true, op, status: saved.status, out: opts.out,
    reportSha256: sha256(bytes), pin: body.pin, summary: body.summary
  };
  if (saved.warning) out.warning = saved.warning;
  printJson(out);
  return EXIT.OK;
}

function str(v, field, optional) {
  if (v === undefined && optional) return null;
  if (typeof v !== 'string' || v === '') throw usage('manifest: "' + field + '" must be a non-empty string');
  return v;
}

function bool(v, field) {
  if (v === undefined) return false;
  if (typeof v !== 'boolean') throw usage('manifest: "' + field + '" must be a boolean');
  return v;
}

const JOB_KEYS = new Set(['name', 'op', 'file', 'base', 'rev', 'key', 'numeric', 'migration',
  'confirmMigration', 'expectPin', 'expectPinFile', 'includeSamples']);

function validateManifest(doc, mdir, maxBytes) {
  if (!isObj(doc) || doc.version !== 1 || !Array.isArray(doc.jobs)) {
    throw usage('manifest must be {"version":1,"jobs":[...]}');
  }
  for (const k of Object.keys(doc)) if (k !== 'version' && k !== 'jobs') throw usage('manifest: unknown key "' + k + '"');
  if (doc.jobs.length < 1 || doc.jobs.length > MAX_JOBS) throw usage('manifest: 1..' + MAX_JOBS + ' jobs required');
  const seen = new Set();
  const rp = (p) => path.resolve(mdir, p);
  return doc.jobs.map((j, i) => {
    if (!isObj(j)) throw usage('manifest: job ' + i + ' must be an object');
    for (const k of Object.keys(j)) if (!JOB_KEYS.has(k)) throw usage('manifest: job ' + i + ' has unknown key "' + k + '"');
    const name = str(j.name, 'name');
    if (!JOB_NAME_RE.test(name)) throw usage('manifest: bad job name "' + name + '"');
    if (seen.has(name)) throw usage('manifest: duplicate job name "' + name + '"');
    seen.add(name);
    const op = j.op;
    if (op !== 'compare' && op !== 'validate') throw usage('manifest: job "' + name + '" op must be compare or validate');
    const key = str(j.key, 'key');
    const numeric = j.numeric === undefined ? '' : (typeof j.numeric === 'string' ? j.numeric : (() => { throw usage('manifest: "numeric" must be a string'); })());
    if (j.expectPin !== undefined && j.expectPinFile !== undefined) throw usage('manifest: job "' + name + '" has both expectPin and expectPinFile');
    const job = {
      name, op, key, numeric, maxBytes,
      confirmMigration: bool(j.confirmMigration, 'confirmMigration'),
      includeSamples: bool(j.includeSamples, 'includeSamples'),
      expectPin: j.expectPin !== undefined ? str(j.expectPin, 'expectPin') : null,
      expectPinFile: j.expectPinFile !== undefined ? rp(str(j.expectPinFile, 'expectPinFile')) : null,
      migration: null, base: null, rev: null
    };
    if (op === 'compare') {
      if (j.file !== undefined) throw usage('manifest: compare job "' + name + '" must not set "file"');
      job.base = rp(str(j.base, 'base'));
      job.rev = rp(str(j.rev, 'rev'));
      job.migration = j.migration !== undefined ? rp(str(j.migration, 'migration')) : null;
    } else {
      if (j.base !== undefined || j.rev !== undefined || j.migration !== undefined || j.confirmMigration !== undefined) {
        throw usage('manifest: validate job "' + name + '" accepts only file/key/numeric/expectPin/expectPinFile/includeSamples');
      }
      job.base = rp(str(j.file, 'file'));
    }
    return job;
  });
}

async function cmdBatch(argv) {
  const { opts, pos } = parseArgs(argv, { flags: { 'out-dir': 'value', 'max-bytes': 'value' }, positional: 1 });
  if (!opts['out-dir']) throw usage('--out-dir is required');
  const maxBytes = opts['max-bytes'] !== undefined ? parsePosInt(opts['max-bytes'], '--max-bytes') : null;
  const mpath = path.resolve(pos[0]);
  let doc;
  try { doc = JSON.parse(readSmallText(mpath, MANIFEST_MAX, 'manifest')); }
  catch (e) { if (e instanceof CliError) throw e; throw usage('manifest is not valid JSON'); }
  const jobs = validateManifest(doc, path.dirname(mpath), maxBytes);
  const outDir = path.resolve(opts['out-dir']);
  let ds;
  try { ds = fs.statSync(outDir); }
  catch (e) { throw new CliError(EXIT.IO, 'OUT_DIR', 'output directory not accessible: ' + (e.code || e.message)); }
  if (!ds.isDirectory()) throw new CliError(EXIT.IO, 'OUT_DIR', 'output directory is not a directory');
  engine();

  const rows = [];
  let failed = 0;
  for (const job of jobs) {
    const row = { name: job.name };
    try {
      const { bytes } = await executeJob(job);
      const saved = saveOrThrow(path.join(outDir, job.name + '.report.json'), bytes);
      row.status = saved.status;
      row.exit = 0;
      row.reportSha256 = sha256(bytes);
      if (saved.warning) row.warning = saved.warning;
    } catch (e) {
      failed++;
      const ce = e instanceof CliError ? e : new CliError(EXIT.INTERNAL, 'INTERNAL', String(e && e.message));
      row.status = 'failed';
      row.exit = ce.exit;
      row.code = ce.code;
      row.message = ce.message;
    }
    rows.push(row);
  }
  printJson({ ok: failed === 0, total: rows.length, failed, jobs: rows });
  return failed === 0 ? EXIT.OK : EXIT.BATCH;
}

async function cmdVerifyPin(argv) {
  const { opts, pos } = parseArgs(argv, { flags: { 'expect-pin': 'value', 'expect-pin-file': 'value' }, positional: 1 });
  if ((opts['expect-pin'] === undefined) === (opts['expect-pin-file'] === undefined)) {
    throw usage('give exactly one of --expect-pin and --expect-pin-file');
  }
  const expected = opts['expect-pin'] !== undefined ? opts['expect-pin'] : readPinFile(path.resolve(opts['expect-pin-file']));
  const doc = loadReportFile(path.resolve(pos[0]));
  if (doc.body.pin !== expected) {
    throw new CliError(EXIT.FAIL, 'PIN_MISMATCH', 'expected pin does not equal the pin recorded in the report');
  }
  printJson({ ok: true, integrity: 'verified', pin: 'matched' });
  return EXIT.OK;
}

async function cmdInspect(argv) {
  const { pos } = parseArgs(argv, { flags: {}, positional: 1 });
  const doc = loadReportFile(path.resolve(pos[0]));
  const b = doc.body;
  printJson({
    ok: true, integrity: 'verified', format: doc.format, hasSamples: b.samples !== undefined,
    body: { op: b.op, status: b.status, summary: b.summary, pin: b.pin, pinCheck: b.pinCheck,
      data: b.data, contract: b.contract, provenance: b.provenance }
  });
  return EXIT.OK;
}

async function cmdRecover(argv) {
  const { opts, pos } = parseArgs(argv, { flags: { apply: 'bool', 'min-age': 'value' }, positional: 1 });
  let minAge = 300;
  if (opts['min-age'] !== undefined) {
    if (!/^(0|[1-9][0-9]{0,9})$/.test(opts['min-age'])) throw usage('--min-age must be a non-negative integer (seconds)');
    minAge = Number(opts['min-age']);
  }
  const apply = opts.apply === true;
  const { results, conflicts } = recoverDir(pos[0], apply, minAge);
  printJson({ ok: conflicts === 0, apply, minAgeSeconds: minAge, conflicts, results });
  return conflicts === 0 ? EXIT.OK : EXIT.CONFLICT;
}

async function main(argv) {
  const cmd = argv[0];
  const rest = argv.slice(1);
  switch (cmd) {
    case 'compare': case 'validate': return cmdRun(cmd, rest);
    case 'batch': return cmdBatch(rest);
    case 'verify-pin': return cmdVerifyPin(rest);
    case 'inspect': return cmdInspect(rest);
    case 'recover': return cmdRecover(rest);
    case '--version': case 'version': process.stdout.write(TOOL.name + ' ' + TOOL.version + '\n'); return EXIT.OK;
    case 'help': case '--help': case '-h': process.stdout.write(HELP); return EXIT.OK;
    case undefined: throw usage('no command given\n' + HELP);
    default: throw usage('unknown command "' + cmd + '"');
  }
}

process.stdout.on('error', () => {});
main(process.argv.slice(2)).then(
  (code) => { process.exitCode = code; },
  (err) => {
    const ce = err instanceof CliError ? err : new CliError(EXIT.INTERNAL, 'INTERNAL', String(err && err.message));
    process.stderr.write(JSON.stringify(canon({ ok: false, error: { code: ce.code, exit: ce.exit, message: ce.message } })) + '\n');
    process.exitCode = ce.exit;
  }
);
