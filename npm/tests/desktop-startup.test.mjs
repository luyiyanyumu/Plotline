import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { tmpdir } from 'node:os'
import { prepareBundledServices } from '../desktop-startup.mjs'

async function fixture(t) {
  const home = await mkdtemp(join(tmpdir(), 'code-agent bundled ports '))
  t.after(() => rm(home, { recursive: true, force: true }))
  return { home, env: {}, services: [{ id: 'backend', port: 18765 }, { id: 'frontend', port: 15185 }],
    invalidateIdentity() {}, async status() { return this.services.map(service => ({ ...service, state: 'healthy' })) } }
}

test('reopening an installed app reuses remembered service ports', async t => {
  const manager = await fixture(t)
  await writeFile(join(manager.home, 'desktop-services.json'), JSON.stringify({ backend: 23451, frontend: 23452 }))
  await prepareBundledServices(manager)
  assert.deepEqual(manager.services.map(service => service.port), [23451, 23452])
  assert.equal(manager.services[0].url, 'http://127.0.0.1:23451')
  assert.equal(manager.services[1].url, 'http://127.0.0.1:23452/')
})

test('the Rust edition has separate defaults and keeps explicit test ports', async t => {
  const manager = await fixture(t)
  manager.bundledRuntime = { rustHarness: 'rust-agent/plotline-engine.exe' }
  await prepareBundledServices(manager)
  assert.deepEqual(manager.services.map(service => service.port), [8875, 8876])
  manager.env.CODE_AGENT_LAUNCHER_BACKEND_PORT = '23487'
  await prepareBundledServices(manager)
  assert.deepEqual(manager.services.map(service => service.port), [23487, 8876])
})

test('foreign ports are replaced and persisted without stopping any other project', async t => {
  const manager = await fixture(t)
  manager.status = async () => manager.services.map(service => ({ ...service, state: 'foreign' }))
  await prepareBundledServices(manager)
  assert.notEqual(manager.services[0].port, 18765)
  assert.notEqual(manager.services[1].port, 15185)
  assert.notEqual(manager.services[0].port, manager.services[1].port)
  assert.deepEqual(JSON.parse(await readFile(join(manager.home, 'desktop-services.json'), 'utf8')),
    Object.fromEntries(manager.services.map(service => [service.id, service.port])))
})

test('Windows port preparation shares its ownership snapshot without waiting on HTTP', async t => {
  const manager = await fixture(t)
  manager.platform = 'win32'
  const snapshot = {
    backend: { pid: null, owned: false, detail: 'not-listening' },
    frontend: { pid: 4321, owned: true, detail: 'verified-workspace-process' },
  }
  let inspections = 0
  manager.identities = async fresh => { assert.equal(fresh, true); inspections++; return snapshot }
  manager.status = async () => assert.fail('no HTTP health check is needed to choose ports')
  assert.equal(await prepareBundledServices(manager), snapshot)
  assert.equal(inspections, 1)
  assert.deepEqual(manager.services.map(service => service.port), [18765, 15185])
})

test('ambiguous Windows listeners relocate and cannot become the new ports’ initial ownership', async t => {
  const manager = await fixture(t)
  manager.platform = 'win32'
  manager.identities = async () => ({
    backend: { pid: null, owned: false, detail: 'multiple-listener-owners' },
    frontend: { pid: 4321, owned: false, detail: 'unrecognized-process' },
  })
  manager.status = async () => assert.fail('foreign software need not answer an HTTP request')
  assert.equal(await prepareBundledServices(manager), undefined)
  const ports = manager.services.map(service => service.port)
  assert.ok(ports.every(port => ![18765, 15185].includes(port)))
  assert.notEqual(ports[0], ports[1])
})

test('explicit isolated ports are validated and take precedence over remembered ports', async t => {
  const manager = await fixture(t)
  manager.env.CODE_AGENT_LAUNCHER_BACKEND_PORT = '24001'
  manager.env.CODE_AGENT_LAUNCHER_FRONTEND_PORT = '24002'
  await prepareBundledServices(manager)
  assert.deepEqual(manager.services.map(service => service.port), [24001, 24002])
  manager.env.CODE_AGENT_LAUNCHER_BACKEND_PORT = '0'
  await assert.rejects(prepareBundledServices(manager), /有效/)
  manager.env.CODE_AGENT_LAUNCHER_BACKEND_PORT = '24002'
  await assert.rejects(prepareBundledServices(manager), /相同/)
})
