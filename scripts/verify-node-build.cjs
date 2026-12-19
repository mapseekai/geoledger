#!/usr/bin/env node
// Check the actual executable and the audited support files before package installation.
const assert = require('node:assert/strict');
const { execFileSync } = require('node:child_process');
const { createHash } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const root = process.argv[2] || '/opt/pnpm';
const lock = JSON.parse(fs.readFileSync(process.argv[3] || '/opt/build-policy/node-build.lock.json', 'utf8'));
const readJson = (file) => JSON.parse(fs.readFileSync(path.join(root, file), 'utf8'));
assert.equal(lock.schema, 2);
assert.equal(process.versions.node.split('.')[0], '22');
assert.equal(readJson('package.json').version, lock.pnpm.version);
assert.equal(readJson('dist/node_modules/tar/package.json').version, lock.tar);
assert.equal(createHash('sha256').update(fs.readFileSync(path.join(root, 'Cargo.lock'))).digest('hex'), lock.cargo.sha256);
assert.equal(execFileSync(path.join(root, 'pnpm'), ['--version'], { encoding: 'utf8' }).trim(), lock.pnpm.version);
console.log(`Verified Node ${process.versions.node}, pnpm ${lock.pnpm.version}, tar ${lock.tar} and the native lockfile.`);
