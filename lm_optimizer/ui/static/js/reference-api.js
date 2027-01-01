/* Adapter: map our FastAPI responses into the OpenDesign reference UI data shapes. */
(function () {
  // Distinct colours for every installed model. CSS variables cover the five
  // chart tokens; the rest are fixed hues that stay legible in both themes.
  const COLORS = [
    'var(--chart-1)', 'var(--chart-2)', 'var(--chart-3)', 'var(--chart-4)', 'var(--chart-5)',
    '#7c3aed', '#db2777', '#0891b2', '#65a30d', '#ea580c', '#475569', '#9333ea', '#0f766e'
  ];
  // No model is hidden from the UI. Blender is excluded at the task level.
  const EXCLUDED_MODELS = new Set();

  // null must survive the adapter: the UI shows "—", never a measured zero.
  const round2 = (x) => {
    if (x == null || x === '') return null;
    const n = Number(x);
    return Number.isFinite(n) ? Math.round(n * 100) / 100 : null;
  };
  // Scores are 0–1 in the API and 0–100 in every UI consumer. Convert once.
  const score100 = (x) => {
    if (x == null || x === '') return null;
    const n = Number(x);
    return Number.isFinite(n) ? Math.round(n * 1000) / 10 : null;
  };
  const numberOrNull = (x) => {
    if (x == null || x === '') return null;
    const n = Number(x);
    return Number.isFinite(n) ? n : null;
  };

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
  window.__REF_LADDER = [];
  // Every failed request is recorded so the UI can show a real error banner
  // instead of pretending the API returned an empty list.
  window.__REF_ERRORS = [];

  function noteError(path, message) {
    const text = String(message || 'request failed');
    const last = window.__REF_ERRORS[window.__REF_ERRORS.length - 1];
    if (last && last.path === path && last.message === text) return;
    window.__REF_ERRORS.push({ path, message: text, at: new Date().toISOString() });
  }

  async function req(path, method = 'GET', body) {
    try {
      const res = await fetch(path, {
        method,
        headers: { Accept: 'application/json', 'Content-Type': 'application/json' },
        body: body ? JSON.stringify(body) : undefined
      });
      if (res.status === 204) return { ok: true };
      if (!res.ok) {
        let detail = 'HTTP ' + res.status;
        try {
          const payload = await res.json();
          if (payload && payload.detail) detail += ' — ' + payload.detail;
          else if (payload && payload.error) detail += ' — ' + payload.error;
        } catch (_) { /* non-JSON error body */ }
        noteError(path, detail);
        return null;
      }
      let payload = null;
      try { payload = await res.json(); } catch (_) { payload = null; }
      if (payload && typeof payload === 'object' && 'ok' in payload && payload.ok === false) {
        noteError(path, payload.error || payload.detail || 'request reported failure');
        return null;
      }
      if (payload && typeof payload === 'object' && 'success' in payload && payload.success === false) {
        noteError(path, payload.error || payload.detail || 'request reported failure');
        return null;
      }
      return payload;
    } catch (error) {
      noteError(path, String(error));
      return null;
    }
  }
  const getJSON = (p) => req(p);

  // Delete sandbox history rows (and their files) by verdict or run id.
  window.__REF_DELETE_SANDBOX = (payload) => req('/api/sandbox/runs/clear', 'POST', payload);
  // Copy one artifact to a folder the user chose; returns {saved, size}.
  window.__REF_SAVE_ARTIFACT = (payload) => req('/api/sandbox/save-artifact', 'POST', payload);

  function mapModel(m, i) {
    const name = m.name || m.id;
    return {
      id: m.id, name, label: name, chart: name,
      params: m.parameter_count ? String(m.parameter_count) : '—',
      quant: m.quantization || '—',
      kind: (m.type === 'embedding' || String(m.id).includes('embed')) ? 'embedding' : 'chat',
      color: COLORS[i % COLORS.length],
      // These are not reported by /api/models. Keep them null so the UI says
      // "not reported" instead of inventing 0 layers / 0 threads / no offload.
      gen: null, prefill: null, offload: null, gpuLayers: null, threads: null,
      context: m.context_limit == null ? null : Number(m.context_limit),
      numExperts: m.num_experts == null ? null : Number(m.num_experts),
      isMoe: Boolean(m.is_moe),
      // null = the backend did not report the capability. Keep vision tasks
      // visible for unknown models rather than hiding real evidence.
      vision: m.supports_vision == null ? null : Boolean(m.supports_vision),
      sizeBytes: m.size_bytes == null ? null : Number(m.size_bytes)
    };
  }

  function mapOptimizeStatus(status) {
    const value = String(status || '').toLowerCase();
    if (value === 'success') return 'success';
    if (value === 'running' || value === 'resumed' || value === 'pending') return 'running';
    if (value === 'failed' || value === 'error' || value === 'cancelled' || value === 'canceled') return 'failed';
    return 'completed';
  }

  function mapRun(r) {
    const modelId = r.model && r.model.id ? r.model.id : '';
    return {
      id: r.id,
      name: `${r.profile || 'run'} · ${modelId || 'unknown'}`,
      modelId,
      kind: 'optimize',
      createdAt: (r.started_at || r.created_at) ? new Date(r.started_at || r.created_at) : null,
      status: mapOptimizeStatus(r.status),
      score: score100(r.best_quality),
      latencyMs: r.duration_seconds == null ? null : Math.round(Number(r.duration_seconds) * 1000),
      decodeTps: numberOrNull(r.best_gen_tok_s),
      prefillTps: null,
      contextSize: r.best_context_length == null ? null : Number(r.best_context_length),
      contextFill: null,
      thinkingTokens: null,
      stages: [],
      artifacts: [],
      thinkingEnabled: null,
      thinkingEffort: '',
      promptTokens: null,
      completionTokens: null,
      prompt: '',
      output: r.error || '',
      logs: r.error || '',
      thinking: '',
      raw: '',
      config: {
        profile: r.profile || '—',
        status: r.status || '—',
        stage: r.stage || '—',
        qualityThreshold: r.quality_threshold,
        contextSize: r.best_context_length,
        decodeTps: r.best_gen_tok_s,
        quality: r.best_quality,
        durationSeconds: r.duration_seconds,
        validatedWinner: r.has_validated_winner,
        scoringVersion: r.scoring_version
      },
      firstPassScore: score100(r.first_pass_score),
      scoringVersion: r.scoring_version == null ? null : Number(r.scoring_version),
      tags: r.is_experimental ? ['experimental'] : [],
      favorite: false,
      sandbox: false
    };
  }

  function mapSandboxRun(r) {
    const raw = String(r.status || '').toLowerCase();
    const measured = raw === 'measured' && r.final_score != null;
    // Sidecars are audit material, not a deliverable. A run whose only
    // surviving file is model_output.txt has no viewable answer, even if the
    // raw reply exists.
    const sidecars = new Set(['model_output.txt', 'thinking.log', 'debug.json', 'blender.log']);
    const baseName = (name) => String(name).split('/').pop();
    const viewable = (r.artifacts || []).filter((name) => !sidecars.has(baseName(name)));
    const missingViewable = (r.artifacts_missing || []).filter((name) => !sidecars.has(baseName(name)));
    const empty = r.artifacts_empty || [];
    const allEmpty = viewable.length > 0 && viewable.every((name) => empty.includes(name));
    // A completely absent workdir is retention pruning. A surviving raw
    // sidecar with a missing answer is no output, not a pruned success.
    const pruned = missingViewable.length > 0 && (r.artifacts || []).length === 0;
    const noOutput = !pruned && (viewable.length === 0 || allEmpty);
    let status;
    if (raw === 'cancelled' || raw === 'canceled') status = 'interrupted';
    else if (raw === 'running' || raw === 'pending' || raw === 'resumed') status = 'running';
    else if (raw === 'measured') status = (r.final_success === true ? 'success' : (r.final_success === false ? 'failed' : 'completed'));
    else if (raw === '') status = 'unknown';
    else status = raw;
    // A result without a file the user can open is not a success, even if the
    // historical checks passed. Pruned and empty runs are failed in the UI.
    if (status === 'success' && (pruned || noOutput)) status = 'failed';
    // A historical 100 from a run whose output is gone must not be shown as
    // the headline score or averaged into the model's current quality.
    const headlineScore = measured
      ? score100(
          r.repair_count > 0 && r.penalized_score != null
            ? r.penalized_score
            : (r.first_pass_score != null ? r.first_pass_score : r.final_score)
        )
      : null;
    const settings = r.settings || {};
    const config = Object.assign({}, settings, {
      contextSize: settings.context_length,
      maxTokens: settings.max_output_tokens,
      thinkingEffort: settings.reasoning_effort,
      origin: r.origin || 'local',
      executionBackend: r.execution_backend || '',
      task: r.task || 'sandbox'
    });
    return {
      id: r.run_id || r.id || `${r.model}-${r.task}-${r.ts}`,
      name: r.task || 'sandbox',
      modelId: r.model || '',
      kind: 'sandbox',
      createdAt: r.ts ? new Date(r.ts) : null,
      status,
      // Headline: repaired runs show their penalized score, so the help is
      // visible and the score is honestly lower. A pruned/empty run keeps its
      // historical score in the raw record but is not a current quality result.
      score: (pruned || noOutput) ? null : headlineScore,
      historicalScore: headlineScore,
      finalScore: score100(r.final_score),
      penalizedScore: score100(r.penalized_score),
      firstPassScore: score100(r.first_pass_score),
      scoringVersion: r.scoring_version == null ? null : Number(r.scoring_version),
      latencyMs: r.duration_s == null ? null : Math.round(Number(r.duration_s) * 1000),
      loadMs: r.load_s == null ? null : Math.round(Number(r.load_s) * 1000),
      generateMs: r.generate_s == null ? null : Math.round(Number(r.generate_s) * 1000),
      ttftMs: r.ttft_s == null ? null : Math.round(Number(r.ttft_s) * 1000),
      decodeTps: r.generation_tok_s == null ? null : Number(r.generation_tok_s),
      prefillTps: r.prefill_tok_s == null ? null : Number(r.prefill_tok_s),
      contextSize: settings.context_length == null ? null : Number(settings.context_length),
      contextFill: null,
      thinkingTokens: null,
      thinkingChars: r.thinking_chars == null ? null : Number(r.thinking_chars),
      stages: [], artifacts: r.artifacts || [], artifactsMissing: r.artifacts_missing || [],
      artifactsEmpty: empty, viewableArtifacts: viewable,
      thinkingEnabled: settings.thinking == null ? null : Boolean(settings.thinking),
      thinkingEffort: settings.reasoning_effort || '',
      promptTokens: r.prompt_tokens == null ? null : Number(r.prompt_tokens),
      completionTokens: r.completion_tokens == null ? null : Number(r.completion_tokens),
      prompt: r.prompt_text || '', output: '', logs: r.error || '',
      thinking: '', raw: '', config,
      tags: r.origin === 'frontier' ? ['frontier'] : [],
      favorite: false, sandbox: true,
      workdir: r.workdir || '',
      critical: r.critical_failures || [],
      finalSuccess: r.final_success === true && !pruned && !noOutput,
      pruned,
      noOutput,
      repairCount: r.repair_count || 0,
      backendConnectionStatus: r.backend_connection_status || '',
      toolCallCount: r.tool_call_count == null ? null : Number(r.tool_call_count),
      toolCallErrors: r.tool_call_errors == null ? null : Number(r.tool_call_errors),
      renderMs: r.render_s == null ? null : Math.round(Number(r.render_s) * 1000)
    };
  }

  window.__REF_LOAD = async function () {
    window.__REF_ERRORS.length = 0;
    const [models, runs, sandbox, status, stats, mtp, schedule, settings, loaded, modelNames, prismOutputs, sandboxTasks, ladder] = await Promise.all([
      getJSON('/api/models'), getJSON('/api/runs?limit=500'), getJSON('/api/sandbox/runs?limit=500'),
      getJSON('/api/status'), getJSON('/api/stats'), getJSON('/api/lab/mtp-models'),
      getJSON('/api/schedule/jobs'), getJSON('/api/settings'), getJSON('/api/lab/loaded-models'),
      getJSON('/api/model-names'), getJSON('/api/prism/outputs'), getJSON('/api/lab/sandbox-tasks'),
      getJSON('/api/lab/ladder')
    ]);

    window.__REF_MODELS = (models && models.models ? models.models : [])
      .filter((m) => !EXCLUDED_MODELS.has(String(m.id || '')))
      .map(mapModel);
    window.__REF_RUNS = [
      ...(runs && runs.runs ? runs.runs.map(mapRun) : []),
      ...(sandbox && sandbox.runs ? sandbox.runs.map(mapSandboxRun) : [])
    ]
      .filter((r) => !EXCLUDED_MODELS.has(String(r.modelId || '')))
      .sort((a, b) => b.createdAt - a.createdAt);
    window.__REF_MTP = mtp && mtp.models ? mtp.models : [];
    window.__REF_SCHEDULE = schedule && schedule.jobs ? schedule.jobs : [];
    window.__REF_SETTINGS = settings || {};
    window.__REF_LOADED = loaded && loaded.models ? loaded.models : [];
    window.__REF_MODEL_NAMES = modelNames || {};
    const prism = window.__REF_PRISM;
    window.__REF_PRISM_OUTPUTS = prismOutputs && prismOutputs.outputs ? prismOutputs.outputs : [];
    window.__REF_SANDBOX_TASKS = sandboxTasks && sandboxTasks.tasks ? sandboxTasks.tasks : [];
    window.__REF_LADDER = ladder && ladder.models ? ladder.models : [];

    const hw = status && status.hardware ? status.hardware : {};
    const gpu = (hw.gpus && hw.gpus[0]) || {};
    const active = (status && status.lm_studio) || {};
    const coresPhysical = hw.cpu_cores_physical;
    const coresLogical = hw.cpu_cores_logical;
    window.__REF_SYSTEM = {
      captured: new Date().toLocaleString(),
      os: hw.os || 'unknown',
      build: '',
      cpu: hw.cpu_name || 'unknown',
      cores: coresPhysical || coresLogical
        ? `${coresPhysical || '—'} cores / ${coresLogical || '—'} threads`
        : 'not reported',
      ramTotal: round2(hw.total_ram_gb),
      ramFree: hw.mem_free_gb == null ? null : round2(hw.mem_free_gb),
      gpu: gpu.name || 'unknown',
      gpuExtra: gpu.driver_version
        ? `Driver ${gpu.driver_version}${hw.cuda_version ? ' · CUDA ' + hw.cuda_version : ''}`
        : (hw.cuda_version ? `CUDA ${hw.cuda_version}` : ''),
      vram: round2(gpu.vram_gb),
      diskTotal: hw.disk_total_gb == null ? null : round2(hw.disk_total_gb),
      diskFree: hw.disk_free_gb == null ? null : round2(hw.disk_free_gb),
      python: '',
      provider: active.provider || (loaded && loaded.provider) || 'lm-studio',
      lmConnected: Boolean(active.connected),
      endpoints: [
        {
          name: { 'unsloth': 'Unsloth', 'unsloth-managed': 'Unsloth', 'ollama': 'Ollama', 'llama-cpp': 'llama.cpp', 'llamacpp': 'llama.cpp', 'strata': 'Strata' }[String(active.provider || '').toLowerCase()] || 'LM Studio',
          url: active.url || 'http://127.0.0.1:1234',
          status: active.connected ? 'online' : 'offline',
          active: true
        },
        {
          name: 'Image endpoint',
          url: (prism && prism.url) || 'http://127.0.0.1:8101',
          status: prism && prism.reachable ? 'online' : 'offline',
          active: false
        }
      ],
      stats: stats || {}
    };
    // An image server that is off takes two seconds to answer: never let the
    // whole page wait for it.
    window.__REF_RELOAD_PRISM().then((fresh) => {
      const endpoints = window.__REF_SYSTEM.endpoints;
      const image = endpoints.find((item) => item.name === 'Image endpoint');
      if (image && fresh) {
        image.url = fresh.url || image.url;
        image.status = fresh.reachable ? 'online' : 'offline';
      }
      if (window.__REF_ON_PRISM) window.__REF_ON_PRISM();
    });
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

  window.__REF_START_SANDBOX_RUN = async function (task, model, reasoning, minSpeed, retakes) {
    const payload = {
      task: task, model: model, reasoning: reasoning || 'off', retakes: retakes || 'improve',
      min_speed: (minSpeed == null ? (window.__REF_SETTINGS && window.__REF_SETTINGS.min_speed_tok_s) : minSpeed) || 1.0
    };
    return req('/api/lab/sandbox-run', 'POST', payload);
  };

  window.__REF_SANDBOX_JOB = async function (jobId) {
    return getJSON('/api/lab/sandbox-run/' + encodeURIComponent(jobId));
  };

  window.__REF_DELETE_RUN = async function (runId) {
    return req('/api/runs/' + encodeURIComponent(runId), 'DELETE');
  };

  window.__REF_RUN_PRISM = async function (testId) {
    const result = await req('/api/prism/tests/' + encodeURIComponent(testId), 'POST', {});
    if (result) window.__REF_PRISM_RESULTS[testId] = result;
    return result;
  };

  window.__REF_RELOAD_PRISM = async function () {
    const data = await getJSON('/api/prism/tests');
    if (data) {
      window.__REF_PRISM = data;
      window.__REF_PRISM.reachable = Boolean(data.reachable);
    } else {
      // Keep the previous object for context, but mark it stale so the UI
      // cannot claim the endpoint is online after a failed re-check.
      if (window.__REF_PRISM) window.__REF_PRISM.reachable = false;
    }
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
