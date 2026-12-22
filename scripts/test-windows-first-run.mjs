#!/usr/bin/env node
// Destructive operations are confined to the temporary profile and child processes created here.
import { spawn, execFileSync } from 'node:child_process';
import fs from 'node:fs';
import net from 'node:net';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { chromium } from 'playwright';
import { newsAnswerHasSearchSource, parseEvents, visibleAnswer, workspaceAnswerMatchesTool } from './first-run-sse.mjs';

const root = path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const args = process.argv.slice(2);
const basicOnly = args.includes('--basic-only');
const runtimeIndex = args.indexOf('--runtime');
if (runtimeIndex >= 0 && !args[runtimeIndex + 1]) throw new Error('--runtime requires cpu or vulkan.');
const runtimeVariant = runtimeIndex < 0 ? 'cpu' : args[runtimeIndex + 1].toLowerCase();
if (!['cpu', 'vulkan'].includes(runtimeVariant)) {
  throw new Error(`Unsupported --runtime value: ${runtimeVariant}. Choose cpu or vulkan.`);
}
const exeIndex = args.indexOf('--exe');
if (exeIndex >= 0 && !args[exeIndex + 1]) throw new Error('--exe requires an executable path.');
const executable = path.resolve(exeIndex < 0 ? path.join(root, 'dist-oneclick-ready', 'Odysseus.exe') : args[exeIndex + 1]);
const modelIndex = args.indexOf('--model');
if (modelIndex < 0 || !args[modelIndex + 1]) throw new Error('--model requires an explicitly selected non-Qwen GGUF file.');
const modelFile = path.resolve(args[modelIndex + 1]);
if (process.platform !== 'win32' || !fs.existsSync(executable)) {
  throw new Error(`Windows executable not found: ${executable}`);
}
if (!fs.existsSync(modelFile) || !modelFile.toLowerCase().endsWith('.gguf') ||
    /qwen|(^|[^a-z0-9])(qwq|qvq)(?![a-z])/i.test(modelFile)) {
  throw new Error('The explicitly selected test model must be an existing non-Qwen GGUF file.');
}

function powershell(command, ...values) {
  return execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', command, ...values], {
    encoding: 'utf8', windowsHide: true,
  }).trim();
}

const locked = powershell(
  "try { $m = [System.Threading.Mutex]::OpenExisting('Local\\Odysseus-OneClick'); $m.Dispose(); 'yes' } catch [System.Threading.WaitHandleCannotBeOpenedException] { 'no' }",
);
if (locked !== 'no') throw new Error('Odysseus is running. Exit it from the tray before testing the packaged executable.');

const port = await new Promise((resolve, reject) => {
  const listener = net.createServer();
  listener.once('error', reject);
  listener.listen(0, '127.0.0.1', () => {
    const value = listener.address().port;
    listener.close(error => error ? reject(error) : resolve(value));
  });
});
const origin = `http://127.0.0.1:${port}`;
const modelPortFree = await new Promise(resolve => {
  const listener = net.createServer();
  listener.once('error', () => resolve(false));
  listener.listen(8000, '127.0.0.1', () => listener.close(() => resolve(true)));
});
if (!modelPortFree) throw new Error('Port 8000 is in use. The test will not disturb another model server.');
const profile = fs.mkdtempSync(path.join(os.tmpdir(), 'odysseus-first-run-'));
const data = path.join(profile, 'data');
const env = {
  ...process.env, ODYSSEUS_DATA_DIR: data, APP_BIND: '127.0.0.1', APP_PORT: String(port),
  ODYSSEUS_HEADLESS: '1',
  LOCALAPPDATA: path.join(profile, 'localappdata'),
  DATABASE_URL: `sqlite:///${path.join(data, 'app.db').replaceAll('\\', '/')}`,
  ODYSSEUS_MAIL_ATTACHMENTS_DIR: path.join(data, 'mail-attachments'),
  FASTEMBED_CACHE_PATH: path.join(data, 'fastembed'),
  CHROMADB_HOST: '127.0.0.1', CHROMADB_PORT: String(port),
  ODYSSEUS_SEARCH_PROVIDER: '',
  DATA_BRAVE_API_KEY: '', BRAVE_API_KEY: '', GOOGLE_API_KEY: '', GOOGLE_PSE_CX: '', TAVILY_API_KEY: '', SERPER_API_KEY: '',
};
for (const name of ['AUTH_ENABLED', 'ODYSSEUS_DESKTOP_LOCAL',
  'ODYSSEUS_LLAMA_SERVER', 'ODYSSEUS_ENABLE_DESKTOP_NPX_MCP']) delete env[name];
env.ODYSSEUS_LOCAL_MODEL = path.join(profile, 'stale-legacy-model.gguf');
env.ODYSSEUS_REQUIRE_LOCAL_MODEL = 'true';
const report = { mode: 'packaged', status: 'failed', checks: {}, prompts: [] };
let child;
function startApplication() {
  child = spawn(executable, [], { cwd: root, env, windowsHide: true, stdio: 'ignore' });
  child.on('error', error => { report.startError = error.message; });
}
async function stopApplication() {
  if (!child?.pid || child.exitCode !== null) return;
  const exited = new Promise(resolve => child.once('exit', resolve));
  powershell(
    `$rootPid = ${child.pid}; $all = @(Get-CimInstance Win32_Process); $ids = @($rootPid); for ($i = 0; $i -lt $ids.Count; $i++) { $parent = $ids[$i]; $ids += @($all | Where-Object { $_.ParentProcessId -eq $parent } | ForEach-Object { [int]$_.ProcessId }) }; [array]::Reverse($ids); foreach ($id in $ids) { Stop-Process -Id $id -ErrorAction SilentlyContinue; Wait-Process -Id $id -Timeout 10 -ErrorAction SilentlyContinue }`,
  );
  await exited;
}
async function waitForSetup() {
  const deadline = Date.now() + 1020000;
  while (Date.now() < deadline) {
    if (child.exitCode !== null || report.startError) throw new Error(`Application exited before startup: ${report.startError || child.exitCode}`);
    try {
      const response = await fetch(`${origin}/api/desktop/setup`, { signal: AbortSignal.timeout(2000) });
      if (response.ok) return await response.json();
    } catch { /* The process may still be starting. */ }
    await new Promise(resolve => setTimeout(resolve, 500));
  }
  throw new Error('Application did not become ready before the startup deadline.');
}
let browser;
let page;
try {
  startApplication();
  console.error('Starting Odysseus with isolated first-run data...');
  const status = await waitForSetup();
  if (status.configured || status.runtime_installed) throw new Error('The isolated first-run profile was not empty.');
  if (fs.existsSync(path.join(data, 'desktop-setup.json'))) throw new Error('A model was selected before the user chose one.');
  report.checks.empty_profile = true;
  report.checks.legacy_model_environment_ignored = true;

  console.error('Testing account-free setup, approved runtime installation, and explicit model selection...');
  const browserPath = process.env.ODYSSEUS_TEST_BROWSER;
  browser = await chromium.launch({ headless: true, ...(browserPath ? { executablePath: browserPath } : {}) });
  const context = await browser.newContext();
  page = await context.newPage();
  report.browserErrors = [];
  report.httpErrors = [];
  report.navigations = [];
  page.on('response', response => {
    if (response.status() >= 400) report.httpErrors.push({ status: response.status(), url: response.url() });
  });
  page.on('framenavigated', frame => {
    if (frame === page.mainFrame()) report.navigations.push(frame.url());
  });
  page.on('pageerror', error => report.browserErrors.push(String(error)));
  page.on('console', message => {
    if (message.type() === 'error' && !message.text().startsWith('Failed to load resource:')) {
      report.browserErrors.push(message.text());
    }
  });
  const waitForModel = () => page.waitForFunction(() => {
    const label = document.querySelector('#model-picker-label')?.textContent?.trim();
    return label && !/select model/i.test(label);
  }, null, { timeout: 60000 });
  const waitForShell = () => page.waitForFunction(() => {
    const loader = document.querySelector('#app-loader');
    return !loader || loader.dataset.shellRevealed === 'true';
  }, null, { timeout: 60000 });
  await page.goto(origin);
  if (!page.url().endsWith('/desktop-setup')) throw new Error('The first run did not open the model setup wizard.');
  if (await page.locator('#source').inputValue()) throw new Error('A model source was preselected.');
  await page.locator('#source').selectOption('local_file');
  if (!(await page.locator('#auto-start').isChecked())) throw new Error('Model auto-start was not offered by default.');
  await page.locator('#runtime-variant').selectOption(runtimeVariant);
  await page.locator('#runtime-consent').check();
  for (let attempt = 0; attempt < 2; attempt++) {
    await page.locator('#install-runtime').click();
    await page.waitForFunction(() =>
      document.querySelector('#runtime-status')?.textContent.includes('runtime is installed.') ||
      document.querySelector('#message')?.dataset.error === 'true' ||
      document.querySelector('#message')?.style.color === 'rgb(255, 184, 184)',
    null, { timeout: 300000 });
    if ((await page.locator('#runtime-status').innerText()).includes('runtime is installed.')) break;
    const error = await page.locator('#message').innerText();
    if (attempt === 1) throw new Error(error);
    report.checks.runtime_retry = error;
  }
  await page.locator('#model-path').fill(modelFile);
  await page.locator('#start-file').click();
  await page.waitForFunction(() => !location.pathname.endsWith('/desktop-setup') ||
    document.querySelector('#message')?.dataset.error === 'true' ||
    document.querySelector('#message')?.style.color === 'rgb(255, 184, 184)', null, { timeout: 300000 });
  if (page.url().endsWith('/desktop-setup')) {
    throw new Error(await page.locator('#message').innerText());
  }
  await page.locator('textarea#message:visible').waitFor({ state: 'visible', timeout: 300000 });
  await page.waitForFunction(() => typeof document.querySelector('#chat-form')?.onsubmit === 'function', null, { timeout: 60000 });
  await waitForShell();
  report.checks.account_free_setup = true;
  report.checks.approved_runtime_install = true;
  await waitForModel();
  report.checks.model_selected = await page.locator('#model-picker-label').innerText();

  const cases = [
    { name: 'basic', prompt: 'What is 12 multiplied by 7? Reply with the number.', check: answer => /\b84\b/.test(answer) },
    { name: 'greeting', prompt: 'Say hello in one sentence.', check: answer => /\b(hello|hi|greetings)\b/i.test(answer) },
    ...(basicOnly ? [] : [
    { name: 'current_events', web: true, prompt: 'What is happening today? Search for recent news and include source links.', check: newsAnswerHasSearchSource },
    { name: 'installation', prompt: 'What is the full file location of your Odysseus executable on this computer?', check: answer => answer.toLowerCase().replaceAll('/', '\\').includes(executable.toLowerCase().replaceAll('/', '\\')) },
    { name: 'agent_tool', mode: 'agent', prompt: 'Use the get_workspace tool. Reply only with its exact output, without adding anything.', check: workspaceAnswerMatchesTool },
    ]),
  ];
  let resolveResponse = () => {};
  let rejectResponse = () => {};
  let markRequestStarted = () => {};
  await page.route('**/api/chat_stream', async route => {
    const resolve = resolveResponse;
    const reject = rejectResponse;
    markRequestStarted();
    try {
      const response = await route.fetch({ timeout: 180000 });
      const stream = await response.text();
      const headers = response.headers();
      delete headers['content-encoding'];
      delete headers['content-length'];
      await route.fulfill({ response, headers, body: stream });
      resolve({ ok: response.ok(), status: response.status(), stream });
    } catch (error) {
      reject(error);
      await route.abort().catch(() => {});
    }
  });
  for (const [index, test] of cases.entries()) {
    console.error(`Testing prompt: ${test.name}`);
    try {
      const modeButton = page.getByRole('button', { name: test.mode === 'agent' ? 'Agent' : 'Chat', exact: true });
      if (await modeButton.getAttribute('aria-pressed') !== 'true') await modeButton.click();
      if (await modeButton.getAttribute('aria-pressed') !== 'true') throw new Error('Could not select the requested chat mode');
      if (await page.locator('#web-toggle').isChecked() !== Boolean(test.web)) {
        await page.locator('#web-toggle-btn').click();
      }
      let timer;
      let startTimer;
      let rejectStart;
      const requestStarted = new Promise((resolve, reject) => {
        markRequestStarted = () => { clearTimeout(startTimer); resolve(); };
        rejectStart = reject;
      });
      const responsePromise = new Promise((resolve, reject) => {
        timer = setTimeout(() => reject(new Error('Chat request did not complete within 180 seconds')), 180000);
        resolveResponse = value => { clearTimeout(timer); resolve(value); };
        rejectResponse = error => { clearTimeout(timer); reject(error); };
      });
      const [captured] = await Promise.all([
        responsePromise,
        requestStarted,
        (async () => {
          await page.locator('textarea#message:visible').fill(test.prompt);
          await page.locator('textarea#message:visible').press('Enter');
          startTimer = setTimeout(() => rejectStart(new Error('The composer did not send the chat request within 15 seconds')), 15000);
        })(),
      ]).finally(() => { clearTimeout(timer); clearTimeout(startTimer); });
      await page.waitForFunction(() => {
        const button = document.querySelector('.send-btn');
        return button && button.dataset.mode !== 'streaming' && !document.querySelector('.msg-ai.streaming');
      }, null, { timeout: 30000 });
      const events = parseEvents(captured.stream);
      const answer = visibleAnswer(events);
      const selectedModelHandledRequest = events.some(event => event.type === 'metrics' &&
        String(event.data?.model || '').toLowerCase().replaceAll('/', '\\') === modelFile.toLowerCase().replaceAll('/', '\\') &&
        event.data?.endpoint_id && event.data.endpoint_id === event.data.requested_endpoint_id);
      const passed = captured.ok && selectedModelHandledRequest &&
        !events.some(event => ['error', 'invalid_sse'].includes(event.type)) && test.check(answer, events);
      report.prompts.push({
        name: test.name, prompt: test.prompt, passed, selected_model_handled_request: selectedModelHandledRequest,
        http_status: captured.status, answer,
        event_types: events.map(event => event.type || (event.thinking ? 'thinking' : event.delta !== undefined ? 'delta' : 'unknown')),
        events: events.filter(event => ['error', 'metrics', 'turn_contract'].includes(event.type)),
        tools: events.filter(event => event.type === 'tool_output').map(event => ({
          tool: event.tool, error: event.error, exit_code: event.exit_code,
          evidence_status: event.evidence_status, output: event.output,
        })),
      });
    } catch (error) {
      const composer = await page.evaluate(() => ({
        value: document.querySelector('#message')?.value || '',
        disabled: document.querySelector('#message')?.disabled,
        button_mode: document.querySelector('.send-btn')?.dataset.mode,
        form_bound: typeof document.querySelector('#chat-form')?.onsubmit === 'function',
        viewport_width: window.innerWidth,
        active_element: document.activeElement?.id,
        loader_present: !!document.querySelector('#app-loader'),
      }));
      report.prompts.push({ name: test.name, prompt: test.prompt, passed: false, error: String(error), composer });
    }
    if (index < cases.length - 1) {
      await page.reload({ waitUntil: 'domcontentloaded' });
      await page.locator('textarea#message:visible').waitFor({ state: 'visible', timeout: 60000 });
      await page.waitForFunction(() => typeof document.querySelector('#chat-form')?.onsubmit === 'function', null, { timeout: 60000 });
      await waitForShell();
      await waitForModel();
    }
  }
  const request = page.context().request;
  const setAutoStart = async value => {
    const response = await request.post(`${origin}/api/desktop/setup/auto-start`, { data: { auto_start: value } });
    if (!response.ok()) throw new Error(`Could not change model auto-start: HTTP ${response.status()}`);
  };
  await setAutoStart(false);
  await page.close();
  page = null;
  await stopApplication();
  startApplication();
  const disabled = await waitForSetup();
  let localModelResponds = false;
  try { localModelResponds = (await fetch('http://127.0.0.1:8000/v1/models', { signal: AbortSignal.timeout(2000) })).ok; } catch {}
  if (!disabled.configured || disabled.auto_start !== false || localModelResponds) {
    throw new Error('Restart with model auto-start disabled did not leave the selected server stopped.');
  }
  report.checks.restart_auto_start_off = true;
  await setAutoStart(true);
  await stopApplication();
  startApplication();
  const enabled = await waitForSetup();
  const modelsResponse = await fetch('http://127.0.0.1:8000/v1/models', { signal: AbortSignal.timeout(5000) });
  const models = await modelsResponse.json();
  if (!enabled.configured || enabled.auto_start !== true || !modelsResponse.ok ||
      !models.data?.some(item => item.id?.toLowerCase().replaceAll('/', '\\') === modelFile.toLowerCase().replaceAll('/', '\\'))) {
    throw new Error('Restart with model auto-start enabled did not serve the selected model.');
  }
  report.checks.restart_auto_start_on = true;
  report.status = report.prompts.every(item => item.passed) && report.browserErrors.length === 0 &&
    !report.httpErrors.some(item => item.status === 401) ? 'passed' : 'failed';
} catch (error) {
  report.error = String(error);
  if (page && !page.isClosed()) {
    report.pageUrl = page.url();
    report.pageText = (await page.locator('body').innerText().catch(() => '')).slice(-4000);
  }
} finally {
  if (browser) await browser.close();
  await stopApplication();
  try { fs.rmSync(profile, { recursive: true, force: true, maxRetries: 10, retryDelay: 500 }); }
  catch (error) { report.cleanupError = String(error); report.status = 'failed'; }
}
console.log(JSON.stringify(report, null, 2));
if (report.status !== 'passed') process.exitCode = 1;
