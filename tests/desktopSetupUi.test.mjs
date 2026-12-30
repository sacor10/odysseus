import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import { chromium } from 'playwright';

const edge = 'C:\\Program Files (x86)\\Microsoft\\Edge\\Application\\msedge.exe';
const executablePath = process.env.ODYSSEUS_TEST_BROWSER || (fs.existsSync(edge) ? edge : undefined);
const html = fs.readFileSync(new URL('../static/desktop-setup.html', import.meta.url), 'utf8');
const script = fs.readFileSync(new URL('../static/js/desktop-setup.js', import.meta.url), 'utf8');

async function setup(t, onTest, options = {}) {
  const browser = await chromium.launch({ headless: true, ...(executablePath ? { executablePath } : {}) });
  t.after(() => browser.close());
  const page = await browser.newPage();
  const setupStatus = options.setupStatus || { runtime_installed: false };
  await page.route('http://odysseus.test/**', async route => {
    const url = new URL(route.request().url());
    if (url.pathname === '/') return route.fulfill({ contentType: 'text/html', body: html });
    if (url.pathname === '/static/js/desktop-setup.js') return route.fulfill({ contentType: 'text/javascript', body: script });
    if (options.routes && options.routes[url.pathname]) return options.routes[url.pathname](route, url);
    if (url.pathname === '/api/desktop/setup') return route.fulfill({ json: setupStatus });
    if (url.pathname === '/api/model-endpoints/test') return onTest(route);
    return route.fulfill({ status: 404, body: 'Unexpected request' });
  });
  await page.goto('http://odysseus.test/');
  if (options.initialSource !== null) {
    await page.locator('#source').selectOption(options.initialSource || 'local_server');
    if ((options.initialSource || 'local_server') === 'local_server') {
      await page.locator('#endpoint-url').fill('http://127.0.0.1:8000/v1');
    }
  }
  return page;
}

test('changing server details clears the previously tested model', async t => {
  const page = await setup(t, route => route.fulfill({ json: { models: ['chosen-model'] } }));
  await page.locator('#test-endpoint').click();
  await page.locator('#endpoint-model').selectOption('chosen-model');
  assert.equal(await page.locator('#start-endpoint').isEnabled(), true);
  await page.locator('#endpoint-url').fill('http://127.0.0.1:9000/v1');
  assert.equal(await page.locator('#start-endpoint').isDisabled(), true);
  assert.equal(await page.locator('#endpoint-model').inputValue(), '');
});

test('an old connection response cannot enable a changed endpoint', async t => {
  let release;
  const pending = new Promise(resolve => { release = resolve; });
  const page = await setup(t, async route => {
    await pending;
    await route.fulfill({ json: { models: ['old-server-model'] } });
  });
  await page.locator('#test-endpoint').click();
  await page.locator('#endpoint-key').fill('changed');
  release();
  await page.getByText('The server details changed. Test the connection again.').waitFor();
  assert.equal(await page.locator('#start-endpoint').isDisabled(), true);
  assert.equal(await page.locator('#endpoint-model').inputValue(), '');
});

test('endpoint model list filters Qwen, QwQ, and QvQ names', async t => {
  const page = await setup(t, route => route.fulfill({
    json: { models: ['Qwen/Qwen2.5-7B', 'owner/QwQ-32B', 'owner/QvQ-72B', 'mistral-local'] },
  }));
  await page.locator('#test-endpoint').click();
  await page.waitForFunction(() => !document.querySelector('#endpoint-model').disabled);
  const options = await page.locator('#endpoint-model option').allTextContents();
  assert.deepEqual(options, ['Choose a model', 'mistral-local']);
});

test('cloud path rejects non-HTTPS URLs before network call and accepts HTTPS URLs', async t => {
  let calls = 0;
  const page = await setup(
    t,
    route => {
      calls++;
      return route.fulfill({ json: { models: ['cloud-model'] } });
    },
    { initialSource: 'cloud' },
  );
  await page.locator('#endpoint-url').fill('http://provider.example/v1');
  await page.locator('#test-endpoint').click();
  await page.getByText('Cloud provider URLs must use HTTPS.').waitFor();
  assert.equal(calls, 0);

  await page.locator('#endpoint-url').fill('https://provider.example/v1');
  await page.locator('#test-endpoint').click();
  await page.waitForFunction(() => !document.querySelector('#endpoint-model').disabled);
  assert.equal(calls, 1);
});

test('download path shows license, size, destination, hardware fit, and requires consent', async t => {
  let downloads = 0;
  const page = await setup(
    t,
    route => route.fulfill({ status: 404 }),
    {
      initialSource: 'download',
      setupStatus: {
        runtime_installed: false,
        installed_runtimes: [],
        recommended_runtime: 'vulkan',
        models_dir: 'C:\\Users\\Test\\.odysseus\\models',
        hardware: {
          ram_gb: 32,
          gpu_detected: true,
          gpu_name: 'Test GPU',
          gpu_vram_gb: 16,
          free_disk_gb: 200,
        },
      },
      routes: {
        '/api/desktop/setup/model-info': route => route.fulfill({
          json: {
            repository: 'owner/sample-gguf',
            revision: 'rev123',
            license: 'apache-2.0',
            files: [{ name: 'sample.gguf', size: 8 * 1024 ** 3, sha256: 'a'.repeat(64) }],
          },
        }),
        '/api/desktop/setup/download': route => {
          downloads++;
          return route.fulfill({ json: { path: 'C:\\Users\\Test\\.odysseus\\models\\owner--sample-gguf\\sample.gguf' } });
        },
      },
    },
  );
  assert.match(await page.locator('#hardware-summary').innerText(), /Test GPU/);
  assert.match(await page.locator('#download-destination').innerText(), /C:\\Users\\Test\\\.odysseus\\models/);
  await page.locator('#repository').fill('owner/sample-gguf');
  await page.locator('#inspect-model').click();
  await page.waitForFunction(() => !document.querySelector('#download-file').disabled);
  assert.match(await page.locator('#model-info').innerText(), /apache-2\.0/);
  const optionText = await page.locator('#download-file option').nth(1).innerText();
  assert.match(optionText, /8\.00 GiB/);
  assert.match(optionText, /fits VRAM estimate/);

  await page.locator('#download-file').selectOption('sample.gguf');
  await page.locator('#download-model').click();
  await page.getByText('Approve the model download first.').waitFor();
  assert.equal(downloads, 0);

  await page.locator('#download-consent').check();
  await page.locator('#download-model').click();
  await page.waitForFunction(() =>
    document.querySelector('#model-path').value.endsWith('sample.gguf'),
  );
  assert.equal(downloads, 1);
});

test('runtime selector defaults to recommended, resets consent on switch, and installs Vulkan', async t => {
  const bodies = [];
  let installed = false;
  const page = await setup(
    t,
    route => route.fulfill({ status: 404 }),
    {
      initialSource: 'local_file',
      setupStatus: {
        runtime_installed: false,
        installed_runtimes: [],
        recommended_runtime: 'vulkan',
      },
      routes: {
        '/api/desktop/setup': route => route.fulfill({
          json: {
            runtime_installed: installed,
            installed_runtimes: installed ? ['vulkan'] : [],
            recommended_runtime: 'vulkan',
          },
        }),
        '/api/desktop/setup/runtime': route => {
          bodies.push(route.request().postDataJSON());
          installed = true;
          return route.fulfill({ json: { installed: true, variant: 'vulkan', path: 'llama-server.exe' } });
        },
      },
    },
  );
  assert.equal(await page.locator('#runtime-variant').inputValue(), 'vulkan');
  assert.equal(await page.locator('#runtime-consent').isChecked(), false);
  await page.locator('#runtime-consent').check();
  await page.locator('#runtime-variant').selectOption('cpu');
  assert.equal(await page.locator('#runtime-consent').isChecked(), false);
  assert.match(await page.locator('#runtime-consent-label').innerText(), /CPU runtime/);

  await page.locator('#runtime-variant').selectOption('vulkan');
  assert.match(await page.locator('#runtime-consent-label').innerText(), /Vulkan GPU runtime/);
  await page.locator('#install-runtime').click();
  await page.getByText('Approve the runtime download before installing it.').waitFor();
  assert.equal(bodies.length, 0);

  await page.locator('#runtime-consent').check();
  await page.locator('#install-runtime').click();
  await page.getByText('The managed Vulkan GPU runtime is installed.').waitFor();
  assert.deepEqual(bodies, [{ consent: true, variant: 'vulkan' }]);
});

test('cancel button aborts an in-flight endpoint test without saving or locking UI', async t => {
  const page = await setup(t, async route => {
    await new Promise(resolve => setTimeout(resolve, 15000));
    await route.fulfill({ json: { models: ['late-model'] } }).catch(() => {});
  });
  await page.locator('#test-endpoint').click();
  await page.locator('#cancel-action').waitFor({ state: 'visible' });
  await page.locator('#cancel-action').click();
  await page.getByText('Cancelled. No model was saved.').waitFor();
  assert.equal(await page.locator('#cancel-action').isVisible(), false);
  assert.equal(await page.locator('#start-endpoint').isDisabled(), true);
});

test('cookbook button opens real cookbook module and auto-inspects picked repo', async t => {
  const page = await setup(
    t,
    route => route.fulfill({ status: 404 }),
    {
      initialSource: 'download',
      setupStatus: {
        runtime_installed: false,
        installed_runtimes: [],
        recommended_runtime: 'vulkan',
        models_dir: 'C:\\Users\\Test\\.odysseus\\models',
        hardware: {
          ram_gb: 64,
          gpu_detected: true,
          gpu_name: 'Test RTX',
          gpu_vram_gb: 16,
          free_disk_gb: 500,
        },
      },
      routes: {
        '/static/js/cookbook.js': route => route.fulfill({
          contentType: 'text/javascript',
          body: `
            const cookbook = {
              open(opts) {
                window.__cookbookOpenedWith = opts;
                document.querySelector('#cookbook-modal').classList.remove('hidden');
              },
              close() {
                document.querySelector('#cookbook-modal').classList.add('hidden');
              },
            };
            export default cookbook;
          `,
        }),
        '/api/desktop/setup/model-info': route => route.fulfill({
          json: {
            repository: 'bartowski/Mistral-Nemo-Instruct-2407-GGUF',
            revision: 'rev999',
            license: 'apache-2.0',
            files: [{ name: 'Mistral-Nemo-Q4_K_M.gguf', size: 7 * 1024 ** 3, sha256: 'b'.repeat(64) }],
          },
        }),
      },
    },
  );

  await page.locator('#open-cookbook').click();
  await page.waitForFunction(() => Boolean(window.__cookbookOpenedWith));
  assert.deepEqual(await page.evaluate(() => window.__cookbookOpenedWith), { tab: 'Search' });
  assert.equal(await page.evaluate(() => document.querySelector('#cookbook-modal').classList.contains('hidden')), false);

  await page.evaluate(() => window.__odysseusSetupPickRepo('bartowski/Mistral-Nemo-Instruct-2407-GGUF'));
  assert.equal(await page.evaluate(() => document.querySelector('#cookbook-modal').classList.contains('hidden')), true);
  assert.equal(await page.locator('#repository').inputValue(), 'bartowski/Mistral-Nemo-Instruct-2407-GGUF');
  await page.waitForFunction(() => !document.querySelector('#download-file').disabled);
  const optionText = await page.locator('#download-file option').nth(1).innerText();
  assert.match(optionText, /Mistral-Nemo-Q4_K_M\.gguf/);
});

test('model tool labels distinguish Ministral agent tools from chat-only names', async () => {
  const { modelToolSupport } = await import('../static/js/modelTools.js');
  assert.equal(modelToolSupport('Ministral-3-8B-Instruct-2512-Q4_K_M.gguf').label, 'Tools');
  assert.equal(modelToolSupport('mistralai/Ministral-3-14B-Instruct-2512-GGUF').search, true);
  assert.equal(modelToolSupport('google/gemma-3-4b-it-qat-q4_0-gguf').label, 'Chat');
  assert.equal(modelToolSupport('some-unknown-model.gguf').tools, false);
});

test('already downloaded models can be reused without another download', async t => {
  const page = await setup(t, route => route.fulfill({ status: 404 }), {
    setupStatus: {
      runtime_installed: true,
      local_models: [{
        path: 'C:\\Users\\Test\\.cache\\huggingface\\hub\\models--mistralai--Ministral-3-8B-Instruct-2512-GGUF\\snapshots\\abc\\Ministral-3-8B-Instruct-2512-Q4_K_M.gguf',
        name: 'Ministral-3-8B-Instruct-2512-Q4_K_M.gguf',
        size: 8 * 1024 ** 3,
        repo_id: 'mistralai/Ministral-3-8B-Instruct-2512-GGUF',
        source: 'huggingface',
      }],
    },
  });
  await page.getByText('Models already on this computer').waitFor();
  assert.equal(await page.locator('.tool-badge').innerText(), 'Tools');
  await page.getByRole('button', { name: 'Use this model' }).click();
  assert.equal(await page.locator('#source').inputValue(), 'local_file');
  assert.match(await page.locator('#model-path').inputValue(), /Ministral-3-8B-Instruct-2512-Q4_K_M\.gguf$/);
  assert.equal(await page.locator('#file-panel').isHidden(), false);
});

test('inspecting a repository offers the cached file instead of a download', async t => {
  const page = await setup(
    t,
    route => route.fulfill({ status: 404 }),
    {
      initialSource: 'download',
      setupStatus: {
        runtime_installed: true,
        local_models: [{
          path: 'C:\\cache\\sample.gguf',
          name: 'sample.gguf',
          size: 8 * 1024 ** 3,
          repo_id: 'owner/sample-gguf',
          source: 'huggingface',
        }],
      },
      routes: {
        '/api/desktop/setup/model-info': route => route.fulfill({
          json: {
            repository: 'owner/sample-gguf',
            revision: 'rev123',
            license: 'apache-2.0',
            files: [{ name: 'sample.gguf', size: 8 * 1024 ** 3, sha256: 'a'.repeat(64) }],
          },
        }),
      },
    },
  );
  await page.locator('#repository').fill('owner/sample-gguf');
  await page.locator('#inspect-model').click();
  await page.getByRole('button', { name: 'Use already downloaded model' }).waitFor();
  assert.equal(await page.locator('#download-model').isHidden(), true);
  await page.getByRole('button', { name: 'Use already downloaded model' }).click();
  assert.equal(await page.locator('#model-path').inputValue(), 'C:\\cache\\sample.gguf');
});

test('welcome page wheel scrolling works with the real stylesheets', async t => {
  const routes = {};
  for (const [, path] of html.matchAll(/href="(\/static\/css\/[^"]+)"/g)) {
    const body = fs.readFileSync(new URL(`..${path}`, import.meta.url), 'utf8');
    routes[path] = route => route.fulfill({ contentType: 'text/css', body });
  }
  const page = await setup(t, route => route.fulfill({ status: 404 }), {
    initialSource: 'download',
    routes,
  });
  await page.setViewportSize({ width: 900, height: 520 });
  await page.waitForFunction(() => document.styleSheets.length >= 22);
  await page.evaluate(() => window.scrollTo(0, 0));
  const before = await page.evaluate(() => document.documentElement.scrollHeight > document.documentElement.clientHeight);
  assert.equal(before, true);
  await page.mouse.move(450, 260);
  await page.mouse.wheel(0, 600);
  await page.waitForFunction(() => window.scrollY > 0 || document.documentElement.scrollTop > 0);
});

test('cookbook marks agent-tool models while browsing', () => {
  const hwfit = fs.readFileSync(new URL('../static/js/cookbook-hwfit.js', import.meta.url), 'utf8');
  const cookbook = fs.readFileSync(new URL('../static/js/cookbook.js', import.meta.url), 'utf8');
  assert.match(hwfit, /modelToolSupport/);
  assert.match(hwfit, /hwfit-tools/);
  assert.match(cookbook, /option value="agent_tools">Agent tools/);
});

test('cookbook defaults to the GPU pool instead of RAM', () => {
  const hwfit = fs.readFileSync(new URL('../static/js/cookbook-hwfit.js', import.meta.url), 'utf8');
  assert.equal(hwfit.includes('ramGb > vramGb'), false);
  assert.match(hwfit, /Default to the GPU\/VRAM pool whenever a GPU is present/);
});

test('desktop backend startup does not block the UI thread', () => {
  const source = fs.readFileSync(new URL('../desktop-maui/OdysseusDesktop/Services/OdysseusBackendService.cs', import.meta.url), 'utf8');
  assert.match(source, /await Task\.Run\(\(\) => StartBackendProcess/);
});

test('setup page loads the same stylesheet cascade as the app', () => {
  const index = fs.readFileSync(new URL('../static/index.html', import.meta.url), 'utf8');
  const hrefs = source => [...source.matchAll(/href="(\/static\/css\/[^"?]+)/g)].map(match => match[1]);
  const appSheets = hrefs(index);
  const setupSheets = hrefs(html);
  assert.ok(appSheets.length > 0);
  assert.deepEqual(setupSheets.slice(0, appSheets.length), appSheets);
  assert.equal(setupSheets.at(-1), '/static/css/desktop-setup.css');
});

test('every control and link is readable with the real stylesheets', async t => {
  const routes = {};
  for (const [, path] of html.matchAll(/href="(\/static\/css\/[^"]+)"/g)) {
    const body = fs.readFileSync(new URL(`..${path}`, import.meta.url), 'utf8');
    routes[path] = route => route.fulfill({ contentType: 'text/css', body });
  }
  const page = await setup(t, route => route.fulfill({ status: 404 }), { routes });
  await page.waitForFunction(() => document.styleSheets.length >= 22);

  const problems = await page.evaluate(() => {
    document.querySelectorAll('main [hidden]').forEach(element => { element.hidden = false; });
    const luminance = color => {
      const [r, g, b] = color.match(/[\d.]+/g).slice(0, 3).map(Number).map(value => {
        const c = value / 255;
        return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const found = [];
    for (const element of document.querySelectorAll('main button, main select, main input:not([type=checkbox])')) {
      const style = getComputedStyle(element);
      const room = element.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
      const needed = parseFloat(style.fontSize) * 1.2;
      if (room < needed) found.push(`${element.id}: ${room}px of room for ${needed}px text`);
    }
    const panel = luminance(getComputedStyle(document.querySelector('main')).backgroundColor);
    for (const link of document.querySelectorAll('main a')) {
      const text = luminance(getComputedStyle(link).color);
      const contrast = (Math.max(text, panel) + 0.05) / (Math.min(text, panel) + 0.05);
      if (contrast < 4.5) found.push(`link "${link.textContent}": contrast ${contrast.toFixed(1)}`);
    }
    return found;
  });
  assert.deepEqual(problems, []);
  if (process.env.ODYSSEUS_SETUP_SHOT) {
    await page.setViewportSize({ width: 900, height: 1000 });
    await page.screenshot({ path: process.env.ODYSSEUS_SETUP_SHOT, fullPage: true });
  }
});

test('cookbook Launch controls are readable with the real stylesheets', async t => {
  const routes = {};
  for (const [, path] of html.matchAll(/href="(\/static\/css\/[^"]+)"/g)) {
    const body = fs.readFileSync(new URL(`..${path}`, import.meta.url), 'utf8');
    routes[path] = route => route.fulfill({ contentType: 'text/css', body });
  }
  const page = await setup(t, route => route.fulfill({ status: 404 }), { routes });
  await page.waitForFunction(() => document.styleSheets.length >= 22);

  const problems = await page.evaluate(() => {
    const modal = document.querySelector('#cookbook-modal');
    modal.classList.remove('hidden');
    modal.querySelector('.cookbook-body').innerHTML = `
      <div class="cookbook-group" data-backend-group="Serve">
        <div class="admin-card">
          <h2>Launch</h2>
          <div style="display:flex;gap:4px;align-items:center;margin-top:4px;">
            <select class="memory-sort-select" id="hwfit-cache-server" style="height:24px;">
              <option>Local</option>
            </select>
            <span class="cookbook-sort-select-wrap">
              <select class="memory-sort-select" id="serve-sort" style="height:24px;padding-left:24px;">
                <option>Name</option>
              </select>
            </span>
          </div>
          <input type="text" class="memory-search-input" id="serve-search" placeholder="Search cached models…" />
          <div class="doclib-grid hwfit-cached-list" id="hwfit-cached-list">
            <div class="doclib-card memory-item">
              <div class="doclib-card-title">Ministral-3-8B-Instruct-2512-GGUF</div>
            </div>
          </div>
        </div>
      </div>`;
    const luminance = color => {
      const [r, g, b] = color.match(/[\d.]+/g).slice(0, 3).map(Number).map(value => {
        const c = value / 255;
        return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
      });
      return 0.2126 * r + 0.7152 * g + 0.0722 * b;
    };
    const found = [];
    for (const element of modal.querySelectorAll('select, input')) {
      const style = getComputedStyle(element);
      const room = element.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
      const needed = parseFloat(style.fontSize) * 1.2;
      if (room < needed) found.push(`${element.id}: ${room}px of room for ${needed}px text`);
      if (element.tagName === 'SELECT' && style.appearance !== 'none') {
        found.push(`${element.id}: native select appearance clips the label`);
      }
    }
    const panel = luminance(getComputedStyle(modal.querySelector('.modal-content')).backgroundColor);
    const title = modal.querySelector('.doclib-card-title');
    const text = luminance(getComputedStyle(title).color);
    const contrast = (Math.max(text, panel) + 0.05) / (Math.min(text, panel) + 0.05);
    if (contrast < 4.5) found.push(`model title contrast ${contrast.toFixed(1)}`);
    return found;
  });
  assert.deepEqual(problems, []);
});
