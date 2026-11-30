import { readFile } from "node:fs/promises";
import { basename, dirname, extname, isAbsolute, join, win32 } from "node:path";
import { pathToFileURL } from "node:url";

const KEY_ENV = "BIOETL_MCP_SHARED_API_KEY";
const BACKEND_UNAVAILABLE = "The shared MCP stdio backend is unavailable.";
const STDIO_ENV = new Set([
  "APPDATA",
  "COMSPEC",
  "HOMEDRIVE",
  "HOMEPATH",
  "LOCALAPPDATA",
  "NPM_CONFIG_CACHE",
  "PATH",
  "PATHEXT",
  "PROCESSOR_ARCHITECTURE",
  "PROGRAMFILES",
  "PROGRAMFILES(X86)",
  "PROGRAMW6432",
  "SYSTEMDRIVE",
  "SYSTEMROOT",
  "TEMP",
  "TMP",
  "USERNAME",
  "USERPROFILE",
  "WINDIR",
]);

function takeProxyKey() {
  const apiKey = process.env[KEY_ENV];
  for (const name of Object.keys(process.env)) {
    const normalizedName = name.toUpperCase();
    if (normalizedName === KEY_ENV || normalizedName.startsWith("MCP_PROXY_")) {
      delete process.env[name];
    }
  }
  if (!apiKey || /[^A-Za-z0-9_-]/u.test(apiKey)) {
    throw new Error("The shared MCP owner requires a valid API key.");
  }
  return apiKey;
}

function stdioEnvironment() {
  const environment = { BIOETL_MCP_SHARED: "1" };
  for (const [name, value] of Object.entries(process.env)) {
    const normalizedName = name.toUpperCase();
    if (STDIO_ENV.has(normalizedName)) {
      environment[normalizedName] = value;
    }
  }
  return environment;
}

function requireAbsolutePath(value) {
  if (typeof value !== "string" || !isAbsolute(value) || value.includes("\0")) {
    throw new Error("The shared MCP owner requires absolute runtime paths.");
  }
}

function requireTimeout(value) {
  if (!Number.isInteger(value) || value < 1 || value > 2147483647) {
    throw new Error("The shared MCP owner requires positive bounded timeouts.");
  }
}

function wrapperArguments(wrapperPath, attachDeja, fetchRuntime) {
  const wrapper = win32.basename(wrapperPath).toLowerCase();
  const isDeja = wrapper === "mcp_deja_wrapper.ps1";
  if (typeof attachDeja !== "boolean" || attachDeja !== isDeja) {
    throw new Error("Protected Deja stdio requires the registered wrapper attachment mode.");
  }
  const args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", wrapperPath];
  if (attachDeja) args.push("-AttachRegistered");
  if (fetchRuntime !== undefined) {
    if (
      wrapper !== "mcp_fetch_wrapper.ps1" ||
      typeof fetchRuntime !== "string" ||
      !/^[A-Za-z]:[\\/]/u.test(fetchRuntime) ||
      fetchRuntime.includes("\0")
    ) {
      throw new Error("A qualified Fetch runtime requires the Fetch wrapper and an absolute local path.");
    }
    args.push("-QualifiedRuntime", fetchRuntime);
  }
  return args;
}

function getPackageRoots(proxyEntryPath) {
  requireAbsolutePath(proxyEntryPath);
  const binDir = dirname(proxyEntryPath);
  const distDir = dirname(binDir);
  const proxyRoot = dirname(distDir);
  const modulesDir = dirname(proxyRoot);
  if (
    basename(proxyEntryPath) !== "mcp-proxy.mjs" ||
    basename(binDir) !== "bin" ||
    basename(distDir) !== "dist" ||
    basename(proxyRoot) !== "mcp-proxy" ||
    basename(modulesDir) !== "node_modules"
  ) {
    throw new Error("The shared MCP owner requires the qualified proxy cache entry.");
  }
  return { proxyRoot, sdkRoot: join(modulesDir, "@modelcontextprotocol", "sdk") };
}

async function requirePackagePin(root, name, version) {
  const packageJson = JSON.parse(await readFile(join(root, "package.json"), "utf8"));
  if (packageJson.name !== name || packageJson.version !== version) {
    throw new Error("The shared MCP owner cache package does not match its pin.");
  }
}

async function loadRuntime(proxyEntryPath) {
  const { proxyRoot, sdkRoot } = getPackageRoots(proxyEntryPath);
  // The Windows launcher qualifies cache ownership and paths before starting Node.
  await Promise.all([
    requirePackagePin(proxyRoot, "mcp-proxy", "6.5.4"),
    requirePackagePin(sdkRoot, "@modelcontextprotocol/sdk", "1.27.1"),
  ]);
  const sdkDist = join(sdkRoot, "dist", "esm");
  const [proxy, { Client }, { StdioClientTransport }, { Server }] = await Promise.all([
    import(pathToFileURL(join(proxyRoot, "dist", "index.mjs")).href),
    import(pathToFileURL(join(sdkDist, "client", "index.js")).href),
    import(pathToFileURL(join(sdkDist, "client", "stdio.js")).href),
    import(pathToFileURL(join(sdkDist, "server", "index.js")).href),
  ]);
  return { ...proxy, Client, StdioClientTransport, Server };
}

function createOwnerHandle(server, client, markBackendClosed) {
  let closing;
  const close = async () => {
    try {
      await server.close();
    } finally {
      await client.close();
    }
  };
  return {
    close() {
      if (!closing) {
        markBackendClosed();
        closing = Promise.resolve().then(close);
      }
      return closing;
    },
  };
}

export async function startProtectedStdioProxy({
  port,
  proxyEntryPath,
  powershellPath,
  wrapperPath,
  attachDeja = false,
  fetchRuntime,
  connectionTimeoutMs = 60000,
  requestTimeoutMs = 300000,
}) {
  const apiKey = takeProxyKey();
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error("The shared MCP owner requires a fixed loopback port.");
  }
  requireAbsolutePath(powershellPath);
  requireAbsolutePath(wrapperPath);
  if (
    basename(powershellPath).toLowerCase() !== "powershell.exe" ||
    extname(wrapperPath).toLowerCase() !== ".ps1"
  ) {
    throw new Error("The shared MCP owner requires a PowerShell executable and wrapper.");
  }
  requireTimeout(connectionTimeoutMs);
  requireTimeout(requestTimeoutMs);
  const args = wrapperArguments(wrapperPath, attachDeja, fetchRuntime);
  const childEnv = stdioEnvironment();

  const { Client, InMemoryEventStore, proxyServer, Server, startHTTPServer, StdioClientTransport } =
    await loadRuntime(proxyEntryPath);
  const client = new Client({ name: "mcp-proxy", version: "1.0.0" }, { capabilities: {} });
  let setBackendReady;
  const backendReady = new Promise((resolve) => { setBackendReady = resolve; });
  let backendClosed = false;
  const markBackendClosed = () => {
    backendClosed = true;
    setBackendReady(false);
  };
  let owner;
  try {
    // A bind error in the pinned HTTP library may exit Node before it can clean up.
    // Acquire the listener before spawning stdio, and gate sessions on the handshake.
    const server = await startHTTPServer({
      apiKey,
      createServer: async () => {
        if (!(await backendReady) || backendClosed) throw new Error(BACKEND_UNAVAILABLE);
        const serverCapabilities = client.getServerCapabilities();
        const session = new Server(client.getServerVersion(), { capabilities: serverCapabilities });
        await proxyServer({
          client,
          requestTimeout: requestTimeoutMs,
          server: session,
          serverCapabilities,
        });
        if (backendClosed) throw new Error(BACKEND_UNAVAILABLE);
        return session;
      },
      eventStore: new InMemoryEventStore(),
      host: "127.0.0.1",
      port,
      sseEndpoint: null,
      streamEndpoint: "/mcp",
    });
    owner = createOwnerHandle(server, client, markBackendClosed);
    client.onclose = () => {
      if (!backendClosed) {
        void owner.close().catch(() => {});
      }
    };
    const transport = new StdioClientTransport({
      command: powershellPath,
      args,
      env: childEnv,
      stderr: "ignore",
    });
    await client.connect(transport, { timeout: connectionTimeoutMs });
    if (backendClosed) throw new Error(BACKEND_UNAVAILABLE);
    setBackendReady(true);
    return owner;
  } catch {
    try {
      if (owner) {
        await owner.close();
      } else {
        markBackendClosed();
        await client.close();
      }
    } catch {
      // Preserve the sanitized startup error.
    }
    throw new Error("The protected shared MCP proxy could not start.");
  }
}
