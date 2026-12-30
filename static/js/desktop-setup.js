'use strict';

const $ = id => document.getElementById(id);
const PROHIBITED_MODEL_RE = /qwen|(?:^|[^a-z0-9])(?:qwq|qvq)(?![a-z])/i;
let busy = false;
let activeController = null;
let inspectedModel = null;
let endpointRevision = 0;
let testedEndpointRevision = null;
let hardwareInfo = null;
let runtimeInitialized = false;

function message(text, error = false) {
  $('message').textContent = text;
  $('message').style.color = error ? '#ffb8b8' : '#c5cede';
  $('message').dataset.error = String(error);
}

async function request(path, options = {}) {
  const signal = options.signal || (activeController ? activeController.signal : undefined);
  const response = await fetch(path, signal ? {...options, signal} : options);
  const body = await response.json();
  if (!response.ok) throw new Error(typeof body.detail === 'string' ? body.detail : `Request failed (${response.status}).`);
  return body;
}

function json(data) {
  return {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)};
}

function resetEndpointSelection() {
  endpointRevision++;
  testedEndpointRevision = null;
  $('endpoint-model').replaceChildren(new Option('Test the connection first', ''));
  $('endpoint-model').disabled = true;
  $('start-endpoint').disabled = true;
}

function updateRuntimeConsentText() {
  const isVulkan = $('runtime-variant').value === 'vulkan';
  $('runtime-consent-text').textContent = isVulkan
    ? ' I approve downloading and installing the Vulkan GPU runtime (approximately 30 MB).'
    : ' I approve downloading and installing the CPU runtime (approximately 27 MB).';
  $('install-runtime').textContent = isVulkan
    ? 'Install Vulkan GPU runtime'
    : 'Install CPU runtime';
}

function memoryFitHint(sizeBytes) {
  if (!hardwareInfo || typeof sizeBytes !== 'number' || sizeBytes <= 0) return '';
  const fileGb = sizeBytes / (1024 ** 3);
  const vramEstimatedGb = fileGb * 1.25 + 2.0;
  const ramEstimatedGb = fileGb * 1.25;
  if (typeof hardwareInfo.gpu_vram_gb === 'number' && vramEstimatedGb <= hardwareInfo.gpu_vram_gb) {
    return 'fits VRAM estimate';
  }
  if (typeof hardwareInfo.ram_gb === 'number' && ramEstimatedGb <= hardwareInfo.ram_gb) {
    return 'fits RAM estimate';
  }
  if (typeof hardwareInfo.ram_gb === 'number' || typeof hardwareInfo.gpu_vram_gb === 'number') {
    return 'may exceed available memory';
  }
  return '';
}

function renderHardwareSummary(status) {
  hardwareInfo = status.hardware || null;
  const parts = [];
  if (hardwareInfo) {
    if (typeof hardwareInfo.ram_gb === 'number') {
      parts.push(`RAM: ${hardwareInfo.ram_gb.toFixed(1)} GiB`);
    }
    if (hardwareInfo.gpu_detected && hardwareInfo.gpu_name) {
      const vram = typeof hardwareInfo.gpu_vram_gb === 'number'
        ? ` (${hardwareInfo.gpu_vram_gb.toFixed(1)} GiB VRAM)`
        : '';
      parts.push(`GPU: ${hardwareInfo.gpu_name}${vram}`);
    } else {
      parts.push('GPU: none detected (CPU runtime available)');
    }
    if (typeof hardwareInfo.free_disk_gb === 'number') {
      parts.push(`Free disk: ${hardwareInfo.free_disk_gb.toFixed(1)} GiB`);
    }
  }
  if (parts.length) {
    $('hardware-summary').textContent = `Detected hardware — ${parts.join(' · ')}`;
    $('hardware-summary').hidden = false;
  }
  if (status.models_dir) {
    $('download-destination').textContent = `Download destination: ${status.models_dir}`;
    $('download-destination').hidden = false;
  }
}

async function run(action) {
  if (busy) return;
  busy = true;
  activeController = new AbortController();
  $('cancel-action').hidden = false;
  try {
    await action(activeController.signal);
  } catch (error) {
    if (error && error.name === 'AbortError') {
      message('Cancelled. No model was saved.', false);
    } else {
      message(error.message, true);
    }
  } finally {
    busy = false;
    activeController = null;
    $('cancel-action').hidden = true;
  }
}

$('cancel-action').addEventListener('click', () => {
  if (activeController) activeController.abort();
});

async function refreshRuntime(signal) {
  const status = await request('/api/desktop/setup', signal ? {signal} : {});
  renderHardwareSummary(status);
  if (!runtimeInitialized) {
    if (status.recommended_runtime === 'vulkan' || status.recommended_runtime === 'cpu') {
      $('runtime-variant').value = status.recommended_runtime;
    }
    updateRuntimeConsentText();
    runtimeInitialized = true;
  }
  const installed = Array.isArray(status.installed_runtimes) ? status.installed_runtimes : [];
  if (installed.includes('vulkan') && installed.includes('cpu')) {
    $('runtime-status').textContent = 'The managed Vulkan GPU and CPU runtimes are installed.';
  } else if (installed.includes('vulkan')) {
    $('runtime-status').textContent = 'The managed Vulkan GPU runtime is installed.';
  } else if (installed.includes('cpu') || status.runtime_installed) {
    $('runtime-status').textContent = 'The managed CPU runtime is installed.';
  } else {
    $('runtime-status').textContent = 'A compatible llama.cpp server is required to run a GGUF file.';
  }
}

$('runtime-variant').addEventListener('change', () => {
  $('runtime-consent').checked = false;
  updateRuntimeConsentText();
});

$('source').addEventListener('change', () => {
  const source = $('source').value;
  $('download-panel').hidden = source !== 'download';
  $('file-panel').hidden = source !== 'local_file' && source !== 'download';
  $('endpoint-panel').hidden = source !== 'local_server' && source !== 'cloud';
  resetEndpointSelection();
  message('');
});

for (const id of ['endpoint-url', 'endpoint-key']) {
  $(id).addEventListener('input', resetEndpointSelection);
}

$('repository').addEventListener('input', () => {
  inspectedModel = null;
  $('download-file').replaceChildren(new Option('Inspect a repository first', ''));
  $('download-file').disabled = true;
  $('download-model').disabled = true;
  $('model-info').textContent = '';
  $('model-card').hidden = true;
  $('download-consent').checked = false;
});

async function inspectRepository(signal) {
  const repo = $('repository').value.trim();
  if (!repo) throw new Error('Enter a model repository.');
  message('Inspecting the public repository...');
  const info = await request('/api/desktop/setup/model-info?repo_id=' + encodeURIComponent(repo), {signal});
  if (!info.files.length) throw new Error('No supported single-file GGUF models with a verifiable SHA-256 were found.');
  inspectedModel = info;
  $('download-file').replaceChildren(new Option('Choose a model file', ''));
  for (const file of info.files) {
    const fit = memoryFitHint(file.size);
    const label = `${file.name} (${(file.size / 1024 ** 3).toFixed(2)} GiB${fit ? ` — ${fit}` : ''})`;
    $('download-file').add(new Option(label, file.name));
  }
  $('download-file').disabled = false;
  $('download-model').disabled = false;
  $('model-info').textContent = `License reported by the model card: ${info.license}. Verify the terms before downloading.`;
  $('model-card').href = `https://huggingface.co/${info.repository}`;
  $('model-card').hidden = false;
  message('Choose a file and review its license before downloading.');
}

$('inspect-model').addEventListener('click', () => run(inspectRepository));

let cookbookSort = 'trending';
let cookbookModels = [];
let cookbookController = null;
let cookbookFitInitialized = false;

function formatCompactCount(value) {
  const num = Number(value) || 0;
  if (num >= 1_000_000) return `${(num / 1_000_000).toFixed(1)}M`;
  if (num >= 1_000) return `${(num / 1_000).toFixed(1)}k`;
  return String(num);
}

function updateCookbookHwBar() {
  const bar = $('cookbook-hw-bar');
  if (!bar) return;
  const parts = [];
  if (hardwareInfo) {
    if (hardwareInfo.gpu_detected && hardwareInfo.gpu_name) {
      const vram = typeof hardwareInfo.gpu_vram_gb === 'number'
        ? ` (${hardwareInfo.gpu_vram_gb.toFixed(1)} GiB VRAM)`
        : '';
      parts.push(`GPU: ${hardwareInfo.gpu_name}${vram}`);
    }
    if (typeof hardwareInfo.ram_gb === 'number') {
      parts.push(`RAM: ${hardwareInfo.ram_gb.toFixed(1)} GiB`);
    }
  }
  if (parts.length) {
    bar.textContent = `Ranking GGUF models for — ${parts.join(' · ')}`;
    bar.hidden = false;
  } else {
    bar.hidden = true;
  }
}

function renderCookbookModels() {
  const list = $('cookbook-list');
  const status = $('cookbook-status');
  const fitsGpuOnly = $('cookbook-fits-gpu').checked;
  const filtered = fitsGpuOnly
    ? cookbookModels.filter(m => m.fit === 'gpu')
    : cookbookModels;

  list.replaceChildren();
  if (!filtered.length) {
    if (fitsGpuOnly && cookbookModels.length) {
      status.textContent = `No models matched "Fits GPU only" out of ${cookbookModels.length} results. Uncheck "Fits GPU only" or search for a smaller model.`;
    } else if (!status.textContent.startsWith('Could not')) {
      status.textContent = 'No matching public GGUF models found.';
    }
    return;
  }

  status.textContent = `Showing ${filtered.length} public GGUF model${filtered.length === 1 ? '' : 's'}. Fit estimates use Q4 size + VRAM headroom.`;

  for (const model of filtered) {
    const card = document.createElement('div');
    card.className = 'cookbook-card';

    const main = document.createElement('div');
    main.className = 'cookbook-card-main';

    const title = document.createElement('div');
    title.className = 'cookbook-card-title';
    title.textContent = model.repository;
    main.appendChild(title);

    const meta = document.createElement('div');
    meta.className = 'cookbook-card-meta';

    const fitLabels = {gpu: 'Fits GPU', ram: 'Fits RAM', tight: 'Tight'};
    if (fitLabels[model.fit]) {
      const badge = document.createElement('span');
      badge.className = `cookbook-badge fit-${model.fit}`;
      badge.textContent = fitLabels[model.fit];
      meta.appendChild(badge);
    }

    const details = [];
    if (typeof model.params_b === 'number') {
      details.push(`${Number.isInteger(model.params_b) ? model.params_b : model.params_b.toFixed(1)}B`);
    }
    if (typeof model.est_q4_gb === 'number') {
      details.push(`~${model.est_q4_gb.toFixed(1)} GiB Q4`);
    }
    if (model.downloads) details.push(`${formatCompactCount(model.downloads)} dl`);
    if (model.likes) details.push(`${formatCompactCount(model.likes)} likes`);
    if (details.length) {
      const span = document.createElement('span');
      span.textContent = details.join(' · ');
      meta.appendChild(span);
    }

    main.appendChild(meta);
    card.appendChild(main);

    const actions = document.createElement('div');
    actions.className = 'cookbook-card-actions';

    const link = document.createElement('a');
    link.href = `https://huggingface.co/${model.repository}`;
    link.target = '_blank';
    link.rel = 'noopener noreferrer';
    link.textContent = 'Card';
    actions.appendChild(link);

    const selectBtn = document.createElement('button');
    selectBtn.type = 'button';
    selectBtn.className = 'primary';
    selectBtn.textContent = 'Select';
    selectBtn.addEventListener('click', () => {
      closeCookbookModal();
      $('repository').value = model.repository;
      $('repository').dispatchEvent(new Event('input'));
      run(inspectRepository);
    });
    actions.appendChild(selectBtn);

    card.appendChild(actions);
    list.appendChild(card);
  }
}

async function loadCookbookModels() {
  if (cookbookController) cookbookController.abort();
  cookbookController = new AbortController();
  const signal = cookbookController.signal;
  const search = $('cookbook-search').value.trim();
  $('cookbook-status').textContent = 'Loading public GGUF models from Hugging Face...';
  $('cookbook-list').replaceChildren();
  try {
    const params = new URLSearchParams({sort: cookbookSort, limit: '30'});
    if (search) params.set('search', search);
    const data = await request('/api/desktop/setup/cookbook?' + params.toString(), {signal});
    if (data.hardware && !hardwareInfo) {
      hardwareInfo = data.hardware;
    }
    updateCookbookHwBar();
    cookbookModels = Array.isArray(data.models) ? data.models : [];
    renderCookbookModels();
  } catch (error) {
    if (error && error.name === 'AbortError') return;
    cookbookModels = [];
    $('cookbook-status').textContent = `Could not load Cookbook models: ${error.message}`;
  }
}

function openCookbookModal() {
  if (!cookbookFitInitialized) {
    $('cookbook-fits-gpu').checked = Boolean(hardwareInfo && hardwareInfo.gpu_detected);
    cookbookFitInitialized = true;
  }
  updateCookbookHwBar();
  $('cookbook-modal').hidden = false;
  $('cookbook-search').focus();
  loadCookbookModels();
}

function closeCookbookModal() {
  if (cookbookController) {
    cookbookController.abort();
    cookbookController = null;
  }
  $('cookbook-modal').hidden = true;
}

$('open-cookbook').addEventListener('click', openCookbookModal);
$('close-cookbook-modal').addEventListener('click', closeCookbookModal);
$('cookbook-modal').addEventListener('click', event => {
  if (event.target === $('cookbook-modal')) closeCookbookModal();
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && !$('cookbook-modal').hidden) closeCookbookModal();
});
$('cookbook-search-btn').addEventListener('click', loadCookbookModels);
$('cookbook-search').addEventListener('keydown', event => {
  if (event.key === 'Enter') {
    event.preventDefault();
    loadCookbookModels();
  }
});
for (const btn of document.querySelectorAll('.cookbook-sort-btn')) {
  btn.addEventListener('click', () => {
    cookbookSort = btn.dataset.cookbookSort || 'trending';
    for (const item of document.querySelectorAll('.cookbook-sort-btn')) {
      item.classList.toggle('active', item === btn);
    }
    loadCookbookModels();
  });
}
$('cookbook-fits-gpu').addEventListener('change', renderCookbookModels);

$('download-model').addEventListener('click', () => run(async signal => {
  if (!inspectedModel || !$('download-file').value) throw new Error('Choose a model file first.');
  if (!$('download-consent').checked) throw new Error('Approve the model download first.');
  message('Downloading the selected model. Large files may take a long time...');
  const result = await request('/api/desktop/setup/download', {
    ...json({
      repo_id: inspectedModel.repository, revision: inspectedModel.revision,
      filename: $('download-file').value, consent: true,
    }),
    signal,
  });
  $('model-path').value = result.path;
  message('Model downloaded. Install the runtime if needed, then start and verify the model.');
}));

$('browse').addEventListener('click', () => run(async signal => {
  const result = await request('/api/desktop/setup/browse', {method: 'POST', signal});
  if (result.path) $('model-path').value = result.path;
}));

$('install-runtime').addEventListener('click', () => run(async signal => {
  const variant = $('runtime-variant').value;
  if (!$('runtime-consent').checked) throw new Error('Approve the runtime download before installing it.');
  message(variant === 'vulkan'
    ? 'Downloading and installing the Vulkan GPU runtime. This may take a few minutes...'
    : 'Downloading and installing the CPU runtime. This may take a few minutes...');
  await request('/api/desktop/setup/runtime', {...json({consent: true, variant}), signal});
  await refreshRuntime(signal);
  message(variant === 'vulkan' ? 'Vulkan GPU runtime installed.' : 'CPU runtime installed.');
}));

$('start-file').addEventListener('click', () => run(async signal => {
  const modelPath = $('model-path').value.trim();
  if (!modelPath) throw new Error('Choose a model file first.');
  message('Loading and testing the model. This may take several minutes...');
  const started = await request('/api/desktop/setup/local-model', {
    ...json({model_path: modelPath, auto_start: $('auto-start').checked}),
    signal,
  });
  const endpoint = await request('/api/model-endpoints/connect-launcher', {method: 'POST', signal});
  const name = started.model.replaceAll('\\', '/').split('/').pop().toLowerCase();
  const models = (endpoint.models || []).filter(model => model.replaceAll('\\', '/').split('/').pop().toLowerCase() === name);
  if (models.length !== 1) throw new Error('The local server did not advertise exactly the selected model.');
  await request('/api/desktop/setup/complete-local', {
    ...json({endpoint_id: endpoint.id, model: models[0]}),
    signal,
  });
  window.location.assign('/');
}));

function endpointForm() {
  const url = $('endpoint-url').value.trim();
  if (!url) throw new Error('Enter a server URL.');
  const parsed = new URL(url);
  if ($('source').value === 'cloud' && parsed.protocol !== 'https:') {
    throw new Error('Cloud provider URLs must use HTTPS.');
  }
  const form = new FormData();
  form.set('base_url', url);
  form.set('api_key', $('endpoint-key').value);
  form.set('endpoint_kind', $('source').value === 'cloud' ? 'api' : 'local');
  return form;
}

$('test-endpoint').addEventListener('click', () => run(async signal => {
  resetEndpointSelection();
  const revision = endpointRevision;
  $('endpoint-model').replaceChildren(new Option('Choose a model', ''));
  message('Testing the connection...');
  const result = await request('/api/model-endpoints/test', {method: 'POST', body: endpointForm(), signal});
  if (revision !== endpointRevision) throw new Error('The server details changed. Test the connection again.');
  const models = (result.models || []).filter(model => !PROHIBITED_MODEL_RE.test(model));
  if (!models.length) throw new Error(result.ping_error || 'No supported models were returned by this server.');
  for (const model of models) $('endpoint-model').add(new Option(model, model));
  testedEndpointRevision = revision;
  $('endpoint-model').disabled = false;
  $('start-endpoint').disabled = false;
  message('Connection successful. Choose a model to test.');
}));

$('start-endpoint').addEventListener('click', () => run(async signal => {
  if (testedEndpointRevision !== endpointRevision) throw new Error('Test the current server connection first.');
  const model = $('endpoint-model').value;
  if (!model) throw new Error('Choose a model first.');
  const revision = endpointRevision;
  const source = $('source').value;
  const form = endpointForm();
  form.set('set_default', 'false');
  form.set('require_models', 'true');
  form.set('shared', 'false');
  message('Connecting and sending a short verification prompt...');
  const endpoint = await request('/api/model-endpoints', {method: 'POST', body: form, signal});
  if (revision !== endpointRevision) throw new Error('The server details changed. Test the connection again.');
  await request('/api/desktop/setup/external-model', {
    ...json({source, endpoint_id: endpoint.id, model}),
    signal,
  });
  $('endpoint-key').value = '';
  window.location.assign('/');
}));

run(refreshRuntime);
