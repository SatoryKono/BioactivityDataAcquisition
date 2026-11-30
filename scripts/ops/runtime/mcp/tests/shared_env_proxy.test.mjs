import assert from "node:assert/strict";
import { mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { startProtectedStdioProxy } from "../shared_env_proxy.mjs";

const FIXTURE_KEY = "fixture-key-not-a-secret";

async function writeFixture(path, content) {
  await mkdir(dirname(path), { recursive: true });
  await writeFile(path, content);
}

test("pinned proxy receives the key separately from the stdio command and environment", async (context) => {
  const cache = await mkdtemp(join(tmpdir(), "bioetl-env-proxy-fixture-"));
  context.after(() => rm(cache, { force: true, recursive: true }));
  const proxy = join(cache, "node_modules", "mcp-proxy");
  const sdk = join(cache, "node_modules", "@modelcontextprotocol", "sdk");
  const sdkManifest = (version) => JSON.stringify({
    name: "@modelcontextprotocol/sdk",
    type: "module",
    version,
  });
  const state = { closed: [], startup: [] };
  globalThis.sharedEnvProxyFixture = state;
  context.after(() => delete globalThis.sharedEnvProxyFixture);
  await Promise.all([
    writeFixture(join(proxy, "package.json"), '{"name":"mcp-proxy","version":"6.5.4"}'),
    writeFixture(join(proxy, "dist", "index.mjs"), `
const state = globalThis.sharedEnvProxyFixture;
state.importEnv = Object.keys(process.env).map((name) => name.toUpperCase());
export class InMemoryEventStore {}
export const proxyServer = async (options) => { state.session = options; };
export async function startHTTPServer(options) {
  state.startup.push("bind");
  if (state.bindFails) throw new Error("synthetic bind failure");
  state.http = options;
  state.pendingSession = options.createServer();
  void state.pendingSession.catch(() => {});
  return { close: async () => { state.closed.push("http"); } };
}`),
    writeFixture(join(sdk, "package.json"), sdkManifest("0.0.0")),
    writeFixture(join(sdk, "dist", "esm", "client", "index.js"), `
const state = globalThis.sharedEnvProxyFixture;
export class Client {
  constructor() { state.client = this; }
  connect(transport, options) {
    state.sessionAtConnect = state.session;
    state.startup.push("connect");
    state.connection = options;
    if (state.closeOnConnect) this.onclose();
  }
  getServerVersion() { return { name: "fixture", version: "0" }; }
  getServerCapabilities() { return { tools: {} }; }
  close() {
    state.closed.push("client");
    this.onclose?.();
  }
}`),
    writeFixture(join(sdk, "dist", "esm", "client", "stdio.js"), `
export class StdioClientTransport {
  constructor(options) {
    const state = globalThis.sharedEnvProxyFixture;
    state.startup.push("stdio");
    state.stdio = options;
  }
}`),
    writeFixture(join(sdk, "dist", "esm", "server", "index.js"), `
export class Server {
  constructor(version, options) { this.version = version; this.options = options; }
}`),
  ]);
  const options = {
    proxyEntryPath: join(proxy, "dist", "bin", "mcp-proxy.mjs"),
    powershellPath: join(cache, "powershell.exe"),
    wrapperPath: join(cache, "wrapper.ps1"),
    port: 15472,
    connectionTimeoutMs: 400,
    requestTimeoutMs: 900,
  };
  const variables = {
    BIOETL_MCP_SHARED_API_KEY: FIXTURE_KEY,
    BIOETL_MCP_SHARED: "0",
    mcp_proxy_api_key: "fixture-ignored-alias",
    MCP_PROXY_TUNNEL: "1",
    NODE_OPTIONS: "--version",
    NPM_CONFIG_CACHE: cache,
    SOME_UNRELATED_TOKEN: "fixture-ignored-token",
  };
  const previous = Object.fromEntries(Object.keys(variables).map((name) => [name, process.env[name]]));
  context.after(() => {
    for (const [name, value] of Object.entries(previous)) {
      if (value === undefined) delete process.env[name];
      else process.env[name] = value;
    }
  });
  Object.assign(process.env, variables);

  await assert.rejects(startProtectedStdioProxy(options), /package does not match its pin/u);
  assert.equal(state.importEnv, undefined);
  await writeFixture(join(sdk, "package.json"), sdkManifest("1.27.1"));
  Object.assign(process.env, variables);
  const owner = await startProtectedStdioProxy(options);
  context.after(() => owner.close());
  const httpSession = await state.pendingSession;

  assert.equal(state.http.apiKey, FIXTURE_KEY);
  assert.equal(state.http.host, "127.0.0.1");
  assert.equal(state.http.port, options.port);
  assert.equal(state.http.sseEndpoint, null);
  assert.equal(state.http.streamEndpoint, "/mcp");
  assert.deepEqual(state.startup, ["bind", "stdio", "connect"]);
  assert.equal(state.sessionAtConnect, undefined);
  assert.equal(state.session.server, httpSession);
  assert.equal(state.session.requestTimeout, options.requestTimeoutMs);
  assert.deepEqual(state.connection, { timeout: options.connectionTimeoutMs });
  assert.equal(state.stdio.command, options.powershellPath);
  assert.deepEqual(state.stdio.args, ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", options.wrapperPath]);
  assert.equal(state.stdio.env.BIOETL_MCP_SHARED, "1");
  assert.equal(state.stdio.env.NPM_CONFIG_CACHE, cache);
  for (const variable of ["BIOETL_MCP_SHARED_API_KEY", "MCP_PROXY_API_KEY", "MCP_PROXY_TUNNEL"]) {
    assert.ok(!state.importEnv.includes(variable));
    assert.ok(!(variable in state.stdio.env));
  }
  assert.ok(!("NODE_OPTIONS" in state.stdio.env));
  assert.ok(!("SOME_UNRELATED_TOKEN" in state.stdio.env));
  assert.ok(!JSON.stringify(state.stdio).includes(FIXTURE_KEY));
  assert.equal(owner.close(), owner.close());
  await owner.close();
  assert.deepEqual(state.closed, ["http", "client"]);

  state.bindFails = true;
  state.startup = [];
  state.closed = [];
  Object.assign(process.env, variables);
  await assert.rejects(startProtectedStdioProxy(options), /protected shared MCP proxy could not start/u);
  assert.deepEqual(state.startup, ["bind"]);
  assert.deepEqual(state.closed, ["client"]);

  state.bindFails = false;
  state.startup = [];
  state.closed = [];
  const dejaOptions = { ...options, wrapperPath: join(cache, "routes\\mcp_deja_wrapper.ps1") };
  for (const invalidOptions of [
    dejaOptions,
    { ...options, attachDeja: true },
    { ...dejaOptions, attachDeja: "true" },
  ]) {
    Object.assign(process.env, variables);
    await assert.rejects(startProtectedStdioProxy(invalidOptions), /requires the registered wrapper attachment mode/u);
  }
  assert.deepEqual(state.startup, []);
  Object.assign(process.env, variables);
  const deja = await startProtectedStdioProxy({ ...dejaOptions, attachDeja: true });
  context.after(() => deja.close());
  await state.pendingSession;
  assert.deepEqual(state.stdio.args, [
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", dejaOptions.wrapperPath, "-AttachRegistered",
  ]);
  state.client.onclose();
  await assert.rejects(state.http.createServer(), /stdio backend is unavailable/u);
  assert.deepEqual(state.closed, ["http", "client"]);
  await deja.close();
  assert.deepEqual(state.closed, ["http", "client"]);

  state.closeOnConnect = true;
  state.closed = [];
  Object.assign(process.env, variables);
  await assert.rejects(startProtectedStdioProxy(options), /protected shared MCP proxy could not start/u);
  await assert.rejects(state.pendingSession, /stdio backend is unavailable/u);
  assert.deepEqual(state.closed, ["http", "client"]);

  state.closeOnConnect = false;
  state.startup = [];
  const fetchOptions = { ...options, wrapperPath: join(cache, "routes\\mcp_fetch_wrapper.ps1") };
  const fetchRuntime = "C:\\Private Fetch Runtime";
  for (const invalidOptions of [
    { ...options, fetchRuntime },
    { ...fetchOptions, fetchRuntime: "relative-runtime" },
    { ...fetchOptions, fetchRuntime: "\\\\host\\share" },
  ]) {
    Object.assign(process.env, variables);
    await assert.rejects(startProtectedStdioProxy(invalidOptions), /qualified Fetch runtime requires/u);
  }
  assert.deepEqual(state.startup, []);
  Object.assign(process.env, variables);
  const fetchOwner = await startProtectedStdioProxy({ ...fetchOptions, fetchRuntime });
  context.after(() => fetchOwner.close());
  await state.pendingSession;
  assert.deepEqual(state.stdio.args, [
    "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", fetchOptions.wrapperPath,
    "-QualifiedRuntime", fetchRuntime,
  ]);
  assert.ok(!JSON.stringify(state.stdio).includes(FIXTURE_KEY));
  await fetchOwner.close();
});
