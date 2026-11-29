/* Adapter: map our FastAPI responses into the OpenDesign reference UI data shapes. */
(function () {
  const COLORS = ['var(--chart-1)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-4)', 'var(--chart-5)'];
  const round2 = (x) => Math.round((Number(x) || 0) * 100) / 100;
  // Explicitly out of scope for every workflow (benchmarks, ladders, lab).
  const EXCLUDED_MODELS = new Set(['thinkingmachines/inkling-2-mini']);

  window.__REF_MODELS = [];
  window.__REF_RUNS = [];
  window.__REF_MTP = [];
  window.__REF_SCHEDULE = [];
  window.__REF_SYSTEM = {};
  window.__REF_SETTINGS = {};
  window.__REF_LOADED = [];
  window.__REF_PRISM = { url: 'http://127.0.0.1:8101', reachable: false, version: '', tests: [] };
  window.__REF_PRISM_RESULTS = {};
  window.__REF_PRISM_OUTPUTS = [];
  window.__REF_SANDBOX_TASKS = [];

  async function req(path, method = 'GET', body) {
    try {
      const res = await fetch(path, {
        method,
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined
      });
      if (!res.ok) return null;
      return await res.json();
    } catch (_) {
      return null;
    }
  }
  const getJSON = (p) => req(p);

  function mapModel(m, i) {
    return {
      id: m.id, name: m.name || m.id, label: m.name || m.id,
      chart: (m.name || m.id).slice(0, 18),
      params: m.parameter_count ? String(m.parameter_count) : (m.params || '—'),
      quant: m.quantization || '—',
      kind: (m.type === 'embedding' || String(m.id).includes('embed')) ? 'embedding' : 'chat',
      color: COLORS[i % COLORS.length],
      gen: 0, prefill: 0, offload: false, gpuLayers: 0, threads: 0,
      context: m.context_limit || 0, sizeBytes: m.size_bytes || 0
    };
  }

  function mapRun(r) {
    const modelId = r.model && r.model.id ? r.model.id : '';
    return {
      id: r.id,
      name: `${r.profile || 'run'} · ${modelId || 'unknown'}`,
      modelId,
      kind: 'optimize',
      createdAt: new Date(r.started_at || r.created_at || Date.now()),
      status: r.status === 'success' ? 'success' : (r.status === 'running' || r.status === 'resumed' ? 'running' : 'failed'),
      score: r.best_quality == null ? null : Number(r.best_quality),
      latencyMs: Math.round((r.duration_seconds || 0) * 1000),
      decodeTps: Number(r.best_gen_tok_s || 0),
      prefillTps: 0,
      contextSize: r.best_context_length || 0,
      contextFill: 0,
      thinkingTokens: 0,
      stages: [],
      artifacts: [],
      thinkingEnabled: false,
      thinkingEffort: '',
      promptTokens: 0,
      completionTokens: 0,
      prompt: '',
      output: r.error || (r.has_validated_winner ? 'Validated winner' : 'No validated winner'),
      logs: r.error || '',
      thinking: '',
      raw: '',
      config: {
        profile: r.profile || '—',
        status: r.status || '—',
        stage: r.stage || '—',
        quality_threshold: r.quality_threshold,
        best_context_length: r.best_context_length,
        best_gen_tok_s: r.best_gen_tok_s,
        best_quality: r.best_quality,
        duration_seconds: r.duration_seconds,
        validated_winner: r.has_validated_winner
      },
      tags: r.is_experimental ? ['experimental'] : [],
      favorite: false,
      sandbox: false
    };
  }

  function mapSandboxRun(r) {
    return {
      id: r.id || `${r.model}-${r.task}-${r.ts}`,
      name: r.task || 'sandbox',
      modelId: r.model || '',
      kind: 'sandbox',
      createdAt: new Date(r.ts || Date.now()),
      status: r.final_success === true ? 'success' : 'failed',
      score: r.final_score == null ? null : Number(r.final_score),
      latencyMs: Math.round((r.duration_s || 0) * 1000),
      decodeTps: 0, prefillTps: 0, contextSize: 0, contextFill: 0,
      thinkingTokens: 0, stages: [], artifacts: r.artifacts || [],
      thinkingEnabled: false, thinkingEffort: '', promptTokens: 0,
      completionTokens: 0, prompt: '', output: '', logs: r.error || '',
      thinking: '', raw: '', config: { origin: r.origin || 'local', tasks: (r.artifacts || []).length },
      tags: r.origin === 'frontier' ? ['frontier'] : [], favorite: false, sandbox: true,
      workdir: r.workdir || '',
      critical: r.critical_failures || [],
      finalSuccess: r.final_success === true,
      repairCount: r.repair_count || 0,
      scoringVersion: r.scoring_version || null
    };
  }

  window.__REF_LOAD = async function () {
    const [models, runs, sandbox, status, stats, mtp, schedule, settings, loaded, prism, prismOutputs, sandboxTasks] = await Promise.all([
      getJSON('/api/models'), getJSON('/api/runs'), getJSON('/api/sandbox/runs'),
      getJSON('/api/status'), getJSON('/api/stats'), getJSON('/api/lab/mtp-models'),
      getJSON('/api/schedule/jobs'), getJSON('/api/settings'), getJSON('/api/lab/loaded-models'),
      getJSON('/api/prism/tests'), getJSON('/api/prism/outputs'), getJSON('/api/lab/sandbox-tasks')
    ]);

    window.__REF_MODELS = (models && models.models ? models.models : [])
      .filter((m) => !EXCLUDED_MODELS.has(String(m.id || '')))
      .map(mapModel);
    window.__REF_RUNS = [
      ...(runs && runs.runs ? runs.runs.map(mapRun) : []),
      ...(sandbox && sandbox.runs ? sandbox.runs.map(mapSandboxRun) : [])
    ].sort((a, b) => b.createdAt - a.createdAt);
    window.__REF_MTP = mtp && mtp.models ? mtp.models : [];
    window.__REF_SCHEDULE = schedule && schedule.jobs ? schedule.jobs : [];
    window.__REF_SETTINGS = settings || {};
    window.__REF_LOADED = loaded && loaded.models ? loaded.models : [];
    window.__REF_PRISM = prism || window.__REF_PRISM;
    window.__REF_PRISM_OUTPUTS = prismOutputs && prismOutputs.outputs ? prismOutputs.outputs : [];
    window.__REF_SANDBOX_TASKS = sandboxTasks && sandboxTasks.tasks ? sandboxTasks.tasks : [];

    const hw = status && status.hardware ? status.hardware : {};
    const gpu = (hw.gpus && hw.gpus[0]) || {};
    const active = (status && status.lm_studio) || {};
    window.__REF_SYSTEM = {
      captured: new Date().toLocaleString(), os: hw.os || 'unknown', build: '',
      cpu: hw.cpu_name || 'unknown',
      cores: `${hw.cpu_cores_physical || '?'} cores / ${hw.cpu_cores_logical || '?'} threads`,
      ramTotal: round2(hw.total_ram_gb),
      ramFree: hw.mem_free_gb == null ? null : round2(hw.mem_free_gb),
      gpu: gpu.name || 'unknown',
      gpuExtra: gpu.driver_version ? `Driver ${gpu.driver_version}${hw.cuda_version ? ' · CUDA ' + hw.cuda_version : ''}` : (hw.cuda_version ? `CUDA ${hw.cuda_version}` : ''),
      vram: round2(gpu.vram_gb),
      diskTotal: hw.disk_total_gb == null ? null : round2(hw.disk_total_gb),
      diskFree: hw.disk_free_gb == null ? null : round2(hw.disk_free_gb),
      python: '',
      provider: active.provider || (loaded && loaded.provider) || 'lm-studio',
      endpoints: [
        { name: 'LM Studio', url: active.url || 'http://127.0.0.1:1234', status: active.connected ? 'online' : 'offline', active: (active.provider || 'lm-studio') === 'lm-studio' },
        { name: 'Image endpoint', url: (prism && prism.url) || 'http://127.0.0.1:8101', status: prism && prism.reachable ? 'online' : 'offline', active: false }
      ],
      stats: stats || {}
    };
  };

  window.__REF_REPROBE = async function () {
    const data = await req('/api/lab/endpoints/reprobe', 'POST', {});
    if (data && data.endpoints) {
      window.__REF_SYSTEM.endpoints = data.endpoints;
      if (data.provider) window.__REF_SYSTEM.provider = data.provider;
      if (window.__REF_ON_ENDPOINTS) window.__REF_ON_ENDPOINTS(data.endpoints);
    }
    return data;
  };

  window.__REF_START_LOADED_POLL = function () {
    setInterval(async () => {
      const data = await getJSON('/api/lab/loaded-models');
      if (!data) return;
      window.__REF_LOADED = data.models || [];
      if (data.provider) window.__REF_SYSTEM.provider = data.provider;
      if (window.__REF_ON_LOADED) window.__REF_ON_LOADED(window.__REF_LOADED);
    }, 10000);
  };

  window.__REF_START_SANDBOX_RUN = async function (task, model, reasoning) {
    return req('/api/lab/sandbox-run', 'POST', {
      task: task, model: model, reasoning: reasoning || 'off'
    });
  };

  window.__REF_SANDBOX_JOB = async function (jobId) {
    return getJSON('/api/lab/sandbox-run/' + encodeURIComponent(jobId));
  };

  window.__REF_RELOAD = async function () {
    await window.__REF_LOAD();
    return true;
  };

  window.__REF_RUN_PRISM = async function (testId) {
    const result = await req('/api/prism/tests/' + encodeURIComponent(testId), 'POST', {});
    if (result) window.__REF_PRISM_RESULTS[testId] = result;
    return result;
  };

  window.__REF_RELOAD_PRISM = async function () {
    const data = await getJSON('/api/prism/tests');
    if (data) window.__REF_PRISM = data;
    return window.__REF_PRISM;
  };

  window.__REF_ADD_JOB = function (payload) { return req('/api/schedule/jobs', 'POST', payload); };
  window.__REF_RELOAD_SCHEDULE = async function () {
    const data = await getJSON('/api/schedule/jobs');
    window.__REF_SCHEDULE = data && data.jobs ? data.jobs : [];
    return window.__REF_SCHEDULE;
  };
  window.__REF_SAVE_SETTINGS = function (payload) { return req('/api/settings', 'PUT', payload); };
})();
