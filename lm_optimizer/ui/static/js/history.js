// LM Studio Auto Optimizer - History Page

import { API } from './api.js?v=34';
import { UI } from './ui.js?v=34';

function esc(value) {
    return String(value === null || value === undefined ? "" : value)
        .replace(/&/g, "&amp;")
        .replace(/</g, "&lt;")
        .replace(/>/g, "&gt;")
        .replace(/"/g, "&quot;");
}

const HistoryPage = {
    state: {
        runs: [],
        filteredRuns: [],
        currentFilter: { model: '', profile: '', status: '' },
    },

    async init() {
        UI.init();
        await this.loadRuns();
        await this.loadDuels();
        await this.loadSandboxTaskRuns();
        this.render();  // render() attaches events exactly once
        // Deep link from the Sandbox page to its history section.
        if (window.location.hash === '#sandbox-history') {
            const el = document.getElementById('sandbox-history');
            if (el) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }
    },

    async loadDuels() {
        try {
            const response = await API.getDuels(100);
            this.state.duels = response.duels || [];
        } catch (error) {
            console.error('Failed to load duels:', error);
            this.state.duels = [];
            this.state.duelsError = (error && error.message) || String(error);
        }
    },

    async loadSandboxTaskRuns() {
        try {
            const response = await fetch('/api/sandbox/runs?limit=1000');
            if (!response.ok) throw new Error('HTTP ' + response.status);
            const j = await response.json();
            this.state.sandboxTaskRuns = j.runs || [];
        } catch (error) {
            console.error('Failed to load sandbox task runs:', error);
            this.state.sandboxTaskRuns = [];
            this.state.sandboxTaskRunsError = (error && error.message) || String(error);
        }
    },

    async loadRuns() {
        try {
            const response = await API.getRuns(100);
            this.state.runs = response.runs || [];
            this.state.filteredRuns = this.state.runs;
            this.state.loadError = null;
        } catch (error) {
            console.error('Failed to load runs:', error);
            this.state.loadError = (error && error.message) || String(error);
            this.state.runs = [];
            this.state.filteredRuns = [];
        }
    },

    render() {
        const main = document.getElementById('main-content');
        const err = this.state.loadError
            ? `<div class="card border-red-300"><div class="card-body text-center py-8">`
              + `<h3 class="text-lg font-medium text-red-700">History failed to load.</h3>`
              + `<p class="text-sm text-gray-500 mt-1">${String(this.state.loadError).slice(0, 300)}</p>`
              + `<button class="btn btn-outline mt-4" onclick="window.location.reload()">Retry</button>`
              + `</div></div>`
            : '';
        main.innerHTML = `
            <div class="space-y-8">
                ${err}
                <div class="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
                    <div>
                        <h1 class="text-3xl font-bold text-gray-900">Optimization History</h1>
                        <p class="text-gray-500 mt-1">View and manage all optimization runs</p>
                    </div>
                    <div class="flex gap-2">
                        <button id="resume-all-pending" class="btn btn-success" title="Resume all paused runs from checkpoints">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M14.752 11.168l-3.197-2.132A1 1 0 0010 9.87v4.263a1 1 0 001.555.832l3.197-2.132a1 1 0 000-1.664z"></path>
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M21 12a9 9 0 11-18 0 9 9 0 0118 0z"></path>
                            </svg>
                            Resume All Pending
                        </button>
                        <button id="refresh-history" class="btn btn-outline">
                            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                                <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 4v5h.582m15.356 2A8.001 8.001 0 004.582 9m0 0H9m11 11v-5h-.581m0 0a8.003 8.003 0 01-15.357-2m15.357 2H15"></path>
                            </svg>
                            Refresh
                        </button>
                        <button id="reconcile-runs" class="btn btn-outline" title="Mark dead 'running' runs interrupted (keeps history + checkpoints)">
                            Reconcile Stale
                        </button>
                    </div>
                </div>

                <!-- Filters -->
                <div class="card">
                    <div class="card-body">
                        <div class="grid grid-cols-1 md:grid-cols-4 gap-4">
                            <div>
                                <label class="form-label">Filter by Model</label>
                                <select id="filter-model" class="form-input form-select">
                                    <option value="">All Models</option>
                                    ${this.renderModelOptions()}
                                </select>
                            </div>
                            <div>
                                <label class="form-label">Filter by Profile</label>
                                <select id="filter-profile" class="form-input form-select">
                                    <option value="">All Profiles</option>
                                    <option value="speed">Speed</option>
                                    <option value="balanced">Balanced</option>
                                    <option value="context">Context</option>
                                    <option value="quality">Quality</option>
                                </select>
                            </div>
                            <div>
                                <label class="form-label">Filter by Status</label>
                                <select id="filter-status" class="form-input form-select">
                                    <option value="">All Statuses</option>
                                    <option value="success">Success (validated winner)</option>
                                    <option value="completed_no_validated_winner">Completed, no validated winner</option>
                                    <option value="partial_success">Partial success</option>
                                    <option value="running">Running</option>
                                    <option value="paused">Paused</option>
                                    <option value="interrupted">Interrupted</option>
                                    <option value="failed">Failed</option>
                                    <option value="cancelled">Cancelled</option>
                                </select>
                            </div>
                            <div class="flex items-end">
                                <button id="clear-filters" class="btn btn-outline w-full">Clear Filters</button>
                            </div>
                        </div>
                    </div>
                </div>

                <!-- Runs Table -->
                <div class="card" id="runs-table-container">
                    ${this.renderRunsTable()}
                </div>

                <!-- Sandbox Duels -->
                <div class="flex items-center justify-between mt-8 mb-2" id="sandbox-history">
                    <h2 class="text-xl font-bold text-gray-900">Sandbox Duels</h2>
                    <button id="delete-duels" class="btn btn-outline btn-sm" disabled>Delete selected</button>
                </div>
                <div class="card" id="duels-table-container">
                    ${this.renderDuelsTable()}
                </div>

                <!-- Sandbox Task Runs (single-model lab sandbox) -->
                <div class="flex items-center justify-between mt-8 mb-2" id="sandbox-task-runs">
                    <h2 class="text-xl font-bold text-gray-900">Sandbox Task Runs</h2>
                </div>
                <div class="card" id="sandbox-task-runs-container">
                    ${this.renderSandboxTaskRunsTable()}
                </div>
            </div>
        `;

        this.attachEvents();
    },

    renderDuelsTable() {
        const duels = this.state.duels || [];
        if (this.state.duelsError && !duels.length) {
            return `<div class="card-body"><p class="text-sm text-red-600">Duels failed to load: ${this.state.duelsError}</p></div>`;
        }
        if (!duels.length) {
            return `<div class="card-body"><p class="text-sm text-gray-500">No duels yet — run one from the Sandbox page.</p></div>`;
        }
        return `
            <div class="card-body p-0">
                <div class="table-container">
                    <table class="table">
                        <thead><tr>
                            <th></th><th>Date</th><th>Kind</th><th>Model A vs B</th>
                            <th>Status</th><th>Faster</th><th>Actions</th>
                        </tr></thead>
                        <tbody>
                            ${duels.map(d => `
                                <tr class="duel-row hover:bg-gray-50" data-duel-id="${d.id}">
                                    <td><input type="checkbox" class="duel-checkbox" data-id="${d.id}"></td>
                                    <td class="font-mono text-sm">${new Date(d.created_at).toLocaleString()}</td>
                                    <td><span class="badge badge-info">${d.kind}</span></td>
                                    <td><div class="font-medium text-sm font-mono">${d.model_a}</div>
                                        <div class="text-xs text-gray-500 font-mono">vs ${d.model_b}</div></td>
                                    <td><span class="badge ${UI.getStatusBadge(d.status)}">${d.status}</span>${d.stale ? ' <span class="badge badge-warning" title="Still running with no completion">stale</span>' : ''}</td>
                                    <td class="font-mono">${d.faster || '—'}</td>
                                    <td><button class="btn btn-outline btn-sm view-duel" data-id="${d.id}">View</button></td>
                                </tr>
                                <tr class="duel-detail-row hidden" data-duel-detail="${d.id}">
                                    <td colspan="7"><div class="p-3 duel-detail-body" data-duel-body="${d.id}"></div></td>
                                </tr>
                            `).join('')}
                        </tbody>
                    </table>
                </div>
            </div>
        `;
    },

    async toggleDuelDetail(id) {
        const row = document.querySelector(`[data-duel-detail="${id}"]`);
        const body = document.querySelector(`[data-duel-body="${id}"]`);
        if (!row || !body) return;
        if (!body.dataset.loaded) {
            body.innerHTML = '<p class="text-sm text-gray-500">Loading...</p>';
            try {
                const d = await API.getDuel(id);
                body.innerHTML = this.renderDuelDetail(d);
            } catch (e) {
                body.innerHTML = `<p class="text-sm text-red-600">Failed: ${esc(String((e && e.message) || e).slice(0, 200))}</p>`;
                row.classList.remove('hidden');
                return;
            }
            body.dataset.loaded = '1';
        }
        row.classList.toggle('hidden');
    },

    renderDuelDetail(d) {
        let result = null;
        try {
            result = typeof d.result_json === 'string' ? JSON.parse(d.result_json) : d.result_json;
        } catch (e) {
            result = null;
        }
        const esc = (s) => String(s == null ? '' : s).replace(/[&<>"]/g, (c) => (
            { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
        let inner = `<p class="text-sm"><span class="font-medium">Prompt:</span> ${esc((d.prompt || '').slice(0, 2000))}</p>`;
        if (!result) {
            return inner + `<p class="text-sm text-gray-500 mt-1">${d.status === 'running' ? 'Still running...' : 'No result stored.'}</p>`;
        }
        const sideBlock = (label, s) => {
            if (!s) return '';
            if (s.file_path) {
                let rel = String(s.file_path).replace(/\\/g, '/');
                if (!/[.](html|htm)$/i.test(rel)) rel += '/index.html';
                const url = `/api/sandbox/files?file_path=${encodeURIComponent(rel)}`;
                return `<div><h4 class="font-bold">${label}</h4>`
                    + `<p class="text-xs font-mono text-gray-500">results/sandbox/${esc(s.file_path)}</p>`
                    + `<p class="mt-1"><a class="underline text-blue-600" target="_blank" rel="noopener" href="${url}">Open index.html</a></p></div>`;
            }
            return `<div><h4 class="font-bold">${label} <span class="text-xs font-normal text-gray-500">${s.tok_s ? s.tok_s.toFixed(1) + ' tok/s' : ''}</span></h4>`
                + `<pre class="font-mono text-xs bg-gray-50 p-2 rounded overflow-auto max-h-64 mt-1">${esc((s.text || s.error || '').slice(0, 6000))}</pre></div>`;
        };
        const sa = result.side_a, sb = result.side_b;
        inner += `<div class="grid md:grid-cols-2 gap-4 mt-2">${sideBlock('A', sa)}${sideBlock('B', sb)}</div>`;
        return inner;
    },

    renderSandboxTaskRunsTable() {
        const runs = this.state.sandboxTaskRuns || [];
        if (this.state.sandboxTaskRunsError && !runs.length) {
            return `<div class="card-body"><p class="text-sm text-red-600">Sandbox task runs failed to load: ${this.state.sandboxTaskRunsError}</p></div>`;
        }
        if (!runs.length) {
            return `<div class="card-body"><p class="text-sm text-gray-500">No sandbox task runs yet — run one from the Sandbox page.</p></div>`;
        }
        // Group by model so a page with 60 runs stays readable: one collapsed
        // card per model, expand to see the task runs, each with its own View.
        const byModel = new Map();
        runs.forEach((x, idx) => {
            const key = x.model || 'unknown';
            if (!byModel.has(key)) byModel.set(key, []);
            byModel.get(key).push({ idx, x });
        });
        const models = [...byModel.keys()].sort();
        return `
            <div class="card-body p-0 space-y-2">
                ${models.map(model => {
                    const group = byModel.get(model).slice().sort((a, b) => String(b.x.ts || '').localeCompare(String(a.x.ts || '')));
                    const best = group.reduce((acc, r) => (r.x.final_score != null && (acc == null || r.x.final_score > acc)) ? r.x.final_score : acc, null);
                    const isFrontier = group.some(r => (r.x.origin || 'local') === 'frontier');
                    return `<details class="border-b last:border-0">
                        <summary class="flex items-center justify-between px-4 py-3 cursor-pointer hover:bg-gray-50">
                            <span class="font-mono text-sm font-semibold">${esc(model)}${isFrontier ? ' <span class="badge badge-warning" title="API provider, not this hardware">FRONTIER</span>' : ''}</span>
                            <span class="text-xs text-gray-500">${group.length} run(s) · ${Object.keys(group.reduce((a, r) => { a[r.x.task] = true; return a; }, {})).length} test(s) · best ${best == null ? '-' : Number(best).toFixed(2)}</span>
                        </summary>
                        <div class="table-container px-4 pb-3">
                            <table class="table">
                                <thead><tr>
                                    <th>Time</th><th>Task</th><th>First pass</th><th>Final</th><th>Result</th><th>Duration</th><th>Actions</th>
                                </tr></thead>
                                <tbody>
                                    ${group.map(({ idx, x }) => `
                                        <tr class="sandbox-task-row hover:bg-gray-50" data-run-id="${x.id || x.run_id || idx}">
                                            <td class="font-mono text-sm">${new Date(x.ts || 0).toLocaleString()}</td>
                                            <td>${esc(x.task || '')}</td>
                                            <td class="font-mono font-medium">${x.first_pass_score == null ? '-' : Number(x.first_pass_score).toFixed(3)}</td>
                                            <td class="font-mono">${x.final_score == null ? '-' : Number(x.final_score).toFixed(3)}</td>
                                            <td><span class="badge ${x.final_success ? 'badge-success' : 'badge-error'}">${x.final_success ? 'PASS' : 'FAIL'}</span></td>
                                            <td class="font-mono">${x.duration_s ? Number(x.duration_s).toFixed(0) + 's' : '—'}</td>
                                            <td><button class="btn btn-outline btn-sm view-sandbox-run" data-run-id="${x.id || x.run_id || idx}">View</button></td>
                                        </tr>
                                    `).join('')}
                                </tbody>
                            </table>
                        </div>
                    </details>`;
                }).join('')}
            </div>
        `;
    },

    renderModelOptions() {
        const models = [...new Set(this.state.runs.map(r => r.model.id))];
        return models.map(m => {
            const run = this.state.runs.find(r => r.model.id === m);
            return `<option value="${m}">${esc(run?.model?.name || m)}</option>`;
        }).join('');
    },

    renderRunsTable() {
        if (!this.state.filteredRuns.length) {
            return `
                <div class="card-body">
                    <div class="empty-state">
                        <svg class="empty-state-icon" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                            <path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"></path>
                        </svg>
                        <h3 class="text-lg font-medium text-gray-900">No optimization runs found</h3>
                        <p class="text-gray-500 mt-1">Start your first optimization from the Dashboard</p>
                    </div>
                </div>
            `;
        }

        return `
            <div class="card-body border-b flex items-center gap-2 flex-wrap">
                <span id="bulk-count" class="text-sm text-gray-500">0 selected</span>
                <button id="bulk-compare" class="btn btn-outline btn-sm" disabled>Compare selected</button>
                <button id="bulk-rerun" class="btn btn-outline btn-sm" disabled>Re-run selected</button>
                <button id="bulk-delete" class="btn btn-danger btn-sm" disabled>Delete selected</button>
                <button id="bulk-clear" class="btn btn-outline btn-sm">Clear</button>
            </div>
            <div class="card-body p-0">
                <div class="table-container">
                    <table class="table history-table">
                        <thead>
                            <tr>
                                <th class="w-10"><input type="checkbox" id="select-all-runs" title="Select all visible runs"></th>
                                <th>Date</th>
                                <th>Model</th>
                                <th>Profile</th>
                                <th>Status</th>
                                <th>Best Gen tok/s</th>
                                <th>Quality</th>
                                <th>Duration</th>
                                <th>Configurations</th>
                                <th>Actions</th>
                            </tr>
                        </thead>
                        <tbody>
                            ${this.state.filteredRuns.map(r => `
                                <tr class="run-row hover:bg-gray-50 cursor-pointer" data-run-id="${r.id}">
                                    <td class="text-center"><input type="checkbox" class="run-select" value="${r.id}"></td>
                                    <td class="font-mono text-sm">${new Date(r.created_at).toLocaleString()}</td>
                                    <td class="model-cell">
                                        <div class="font-medium">${esc(r.model?.name || 'unknown')}</div>
                                        <div class="text-xs text-gray-500 font-mono">${esc(r.model?.id || '')}</div>
                                    </td>
                                    <td><span class="badge badge-info">${r.profile}</span></td>
                                    <td><span class="badge ${UI.getStatusBadge(r.status)}">${r.status}</span>${r.stale ? ' <span class="badge badge-warning" title="No fresh checkpoint: process is gone">stale</span> <button class="btn btn-outline btn-sm abandon-run" data-run-id="${r.id}" title="Mark interrupted (keeps history)">Abandon</button>' : ''}</td>
                                    <td class="font-mono">${this.getBestGenSpeed(r)}</td>
                                    <td class="font-mono">${this.getBestQuality(r)}</td>
                                    <td class="font-mono">${r.duration_seconds ? r.duration_seconds.toFixed(1) + 's' : '—'}</td>
                                    <td class="font-mono">${r.config_count ?? r.configurations?.length ?? 0}</td>
                                    <td>
                                        <div class="flex gap-1">
                                            <button class="btn btn-outline btn-sm view-run" data-run-id="${r.id}">View</button>
                                            <button class="btn btn-outline btn-sm delete-run" data-run-id="${r.id}" title="Delete run">🗑</button>
                                        </div>
                                    </td>
                                </tr>
                            `).join('')}
                        </tbody>
                    </table>
                </div>
            </div>
            `;
    },

    getBestGenSpeed(run) {
        // Server-computed winner metrics (list rows carry no full configs).
        if (run.best_gen_tok_s !== undefined && run.best_gen_tok_s !== null) {
            return Number(run.best_gen_tok_s).toFixed(1);
        }
        if (run.configurations && run.best_config_id) {
            const best = run.configurations.find(c => c.id === run.best_config_id);
            if (best?.avg_generation_tok_s) return best.avg_generation_tok_s.toFixed(1);
        }
        return '—';
    },

    getBestQuality(run) {
        if (run.best_quality !== undefined && run.best_quality !== null) {
            return Number(run.best_quality).toFixed(3);
        }
        if (run.configurations && run.best_config_id) {
            const best = run.configurations.find(c => c.id === run.best_config_id);
            if (best?.quality?.overall) return best.quality.overall.toFixed(3);
        }
        return '—';
    },


    attachBulkEvents() {
        // Bulk selection (delete / re-run / compare)
        const boxes = () => Array.from(document.querySelectorAll('.run-select'));
        const selectedIds = () => boxes().filter(b => b.checked).map(b => b.value);
        const updateBulk = () => {
            const n = selectedIds().length;
            const count = document.getElementById('bulk-count');
            if (count) count.textContent = `${n} selected`;
            const del = document.getElementById('bulk-delete');
            const rerun = document.getElementById('bulk-rerun');
            const cmp = document.getElementById('bulk-compare');
            if (del) del.disabled = n === 0;
            if (rerun) rerun.disabled = n === 0;
            if (cmp) cmp.disabled = n < 2;
        };
        boxes().forEach(b => {
            b.addEventListener('click', e => e.stopPropagation());
            b.addEventListener('change', updateBulk);
        });
        document.getElementById('select-all-runs')?.addEventListener('change', (e) => {
            boxes().forEach(b => { b.checked = e.target.checked; });
            updateBulk();
        });
        document.getElementById('bulk-clear')?.addEventListener('click', () => {
            boxes().forEach(b => { b.checked = false; });
            const all = document.getElementById('select-all-runs');
            if (all) all.checked = false;
            updateBulk();
        });
        document.getElementById('bulk-delete')?.addEventListener('click', async () => {
            const ids = selectedIds();
            if (!ids.length) return;
            if (!window.confirm(`Delete ${ids.length} selected run(s) and their configurations?`)) return;
            let ok = 0, failed = 0;
            for (const id of ids) {
                try { await API.deleteRun(id); ok++; }
                catch (err) { failed++; }
            }
            UI.showToast(`Deleted ${ok} run(s)${failed ? `, ${failed} failed (live runs are refused)` : ''}`, failed ? 'warning' : 'success');
            await this.refresh();
        });
        document.getElementById('bulk-rerun')?.addEventListener('click', async () => {
            const ids = selectedIds();
            if (!ids.length) return;
            const run = (this.state.runs || []).find(r => r.id === ids[0]);
            if (!run) { UI.showToast('Selected run not found', 'error'); return; }
            try {
                // Carry the original run's settings instead of resetting them.
                const params = run.benchmark_params || {};
                const request = {
                    model_id: run.model.id,
                    profile: run.profile || (run.profile?.value) || 'balanced',
                    quality_threshold: run.quality_threshold ?? 0.97,
                };
                if (params.advanced_settings && typeof params.advanced_settings === 'object') {
                    request.advanced_settings = params.advanced_settings;
                }
                await API.startOptimization(request);
                UI.showToast(`Re-run started: ${esc(run.model?.id || '')}${ids.length > 1 ? ' (only the first selected model was started)' : ''}`, 'success');
            } catch (err) {
                UI.showToast((err && err.message) || 'Re-run failed', 'error');
            }
        });
        document.getElementById('bulk-compare')?.addEventListener('click', () => {
            const ids = selectedIds();
            if (ids.length < 2) return;
            const runs = ids
                .map(id => (this.state.runs || []).find(r => r.id === id))
                .filter(Boolean);
            const dash = v => (v === null || v === undefined || v === '') ? '—' : v;
            const rows = runs.map(r => `
                <tr>
                    <td class="font-mono text-xs">${esc(r.model?.id || '')}</td>
                    <td>${r.profile}</td>
                    <td>${r.status}</td>
                    <td class="text-right">${r.best_gen_tok_s != null ? Number(r.best_gen_tok_s).toFixed(1) : '—'}</td>
                    <td class="text-right">${r.best_quality != null ? Number(r.best_quality).toFixed(3) : '—'}</td>
                    <td class="text-right">${dash(r.best_context_length)}</td>
                    <td class="text-right">${r.duration_seconds ? Math.round(r.duration_seconds) + 's' : '—'}</td>
                </tr>`).join('');
            UI.openModal(
                '<div class="overflow-auto max-h-[65vh]">'
                + '<table class="table text-sm"><thead><tr>'
                + '<th>Model</th><th>Profile</th><th>Status</th><th>Gen tok/s</th>'
                + '<th>Quality</th><th>Context</th><th>Duration</th>'
                + '</tr></thead><tbody>' + rows + '</tbody></table></div>'
                + '<p class="text-xs text-gray-500 mt-2">Winner metrics per selected run; '
                + 'failed runs are shown too.</p>',
                'Compare selected runs'
            );
        });

        // View run buttons
        document.querySelectorAll('.view-run').forEach(btn => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const runId = btn.dataset.runId;
                window.location.href = `/results/${runId}`;
            });
        });

        // Row click
        document.querySelectorAll('.run-row').forEach(row => {
            row.addEventListener('click', () => {
                window.location.href = `/results/${row.dataset.runId}`;
            });
        });

        // Abandon stale runs (keeps them as interrupted history)
        document.querySelectorAll('.abandon-run').forEach(btn => {
            btn.addEventListener('click', async (e) => {
                e.stopPropagation();
                if (!window.confirm('Mark this dead run as interrupted? (stays in history)')) return;
                try {
                    await API.abandonRun(btn.dataset.runId);
                    UI.showToast('Run marked interrupted', 'success');
                    await this.refresh();
                } catch (err) {
                    UI.showToast((err && err.message) || 'Abandon failed', 'error');
                }
            });
        });

        // Delete run buttons (server refuses live runs with 409)
        document.querySelectorAll('.delete-run').forEach(btn => {
            btn.addEventListener('click', async (e) => {
                e.stopPropagation();
                if (!window.confirm('Delete this run and its configurations?')) return;
                try {
                    await API.deleteRun(btn.dataset.runId);
                    UI.showToast('Run deleted', 'success');
                    await this.refresh();
                } catch (err) {
                    UI.showToast((err && err.message) || 'Delete failed', 'error');
                }
            });
        });

        // Duel expand
        document.querySelectorAll('.view-duel').forEach(btn => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                this.toggleDuelDetail(btn.dataset.id);
            });
        });
        document.querySelectorAll('.duel-row').forEach(row => {
            row.addEventListener('click', (e) => {
                if (e.target.closest('button') || e.target.closest('input')) return;
                this.toggleDuelDetail(row.dataset.duelId);
            });
        });

        // Duel checkboxes + bulk delete
        const delBtn = document.getElementById('delete-duels');
        const syncDel = () => {
            const n = document.querySelectorAll('.duel-checkbox:checked').length;
            if (delBtn) {
                delBtn.disabled = n === 0;
                delBtn.textContent = n ? `Delete selected (${n})` : 'Delete selected';
            }
        };
        document.querySelectorAll('.duel-checkbox').forEach(cb => {
            cb.addEventListener('click', (e) => e.stopPropagation());
            cb.addEventListener('change', syncDel);
        });
        if (delBtn) {
            delBtn.addEventListener('click', async () => {
                const ids = [...document.querySelectorAll('.duel-checkbox:checked')]
                    .map(cb => cb.dataset.id);
                if (!ids.length) return;
                if (!window.confirm(`Delete ${ids.length} duel(s) including generated files?`)) return;
                for (const id of ids) {
                    try {
                        await API.deleteDuel(id);
                    } catch (err) {
                        UI.showToast(`Failed ${id}: ${esc((err && err.message) || err)}`, 'error');
                    }
                }
                await this.loadDuels();
                document.getElementById('duels-table-container').innerHTML = this.renderDuelsTable();
                this.attachEvents();
            });
        }

    },

    attachEvents() {
        // Resume All Pending
        document.getElementById('resume-all-pending')?.addEventListener('click', () => this.resumeAllPending());

        // Reconcile stale running runs (preview → confirm → apply).
        document.getElementById('reconcile-runs')?.addEventListener('click', () => this.reconcileStaleRuns());

        // Refresh — must re-render so the user sees updated rows.
        document.getElementById('refresh-history')?.addEventListener('click', () => this.loadRuns().then(() => this.render()));

        // Filters
        ['model', 'profile', 'status'].forEach(key => {
            const el = document.getElementById(`filter-${key}`);
            if (el) {
                el.addEventListener('change', () => this.applyFilters());
            }
        });

        // Clear filters
        document.getElementById('clear-filters')?.addEventListener('click', () => {
            ['model', 'profile', 'status'].forEach(key => {
                const el = document.getElementById(`filter-${key}`);
                if (el) el.value = '';
            });
            this.applyFilters();
        });

        this.attachBulkEvents();

        // Sandbox task run View buttons
        document.querySelectorAll('.view-sandbox-run').forEach(btn => {
            btn.addEventListener('click', (e) => {
                e.stopPropagation();
                const runId = btn.dataset.runId;
                this.showSandboxTaskRunDetail(runId);
            });
        });
    },

    async showSandboxTaskRunDetail(runId) {
        try {
            const r = await fetch('/api/sandbox/run-id/' + encodeURIComponent(runId));
            if (!r.ok) throw new Error('HTTP ' + r.status);
            const x = await r.json();
            const crit = (x.critical_failures || []).length ? '<ul class="text-xs text-red-600 mt-1">'
                + (x.critical_failures || []).map(function (c) { return '<li>' + esc(c) + '</li>'; }).join('')
                + '</ul>' : '';
            const rel = (x.workdir || '').replace(/^results[\\/](sandbox|bakeoff)[\\/]/, '');
            const artifacts = (x.artifacts || []).length
                ? (x.artifacts || []).map(function (a) {
                    const safeRel = (rel ? rel + '/' : '') + String(a).replace(/\\/g, '/');
                    if (/[.](png|jpg|jpeg|gif|webp)$/i.test(a)) {
                        return '<figure class="inline-block align-top mr-2 mb-2 border rounded p-1">'
                            + '<a href="/api/sandbox/image?file_path=' + encodeURIComponent(safeRel) + '" target="_blank" rel="noopener">'
                            + '<img src="/api/sandbox/image?file_path=' + encodeURIComponent(safeRel) + '" alt="'
                            + esc(a) + '" loading="lazy" style="max-height:120px;max-width:180px;display:block"></a>'
                            + '<figcaption class="text-xs text-gray-500 mt-1 truncate" style="max-width:180px">'
                            + esc(a) + '</figcaption></figure>';
                    }
                    return '<div class="text-xs text-gray-600 font-mono">' + esc(a) + '</div>';
                }).join('')
                : '';
            const detailHtml = `
                <div class="card mt-4"><div class="card-body p-4">
                    <div class="flex items-center justify-between mb-3">
                        <h3 class="font-bold text-lg">Sandbox Task Run Detail</h3>
                        <button class="btn btn-outline btn-sm" onclick="document.getElementById('sandbox-task-detail').innerHTML=''">Close</button>
                    </div>
                    <div id="sandbox-task-detail-content" class="text-sm"><table class="table text-sm"><tbody>
                        <tr><td class="font-bold">Time</td><td>${esc(x.ts || '')}</td></tr>
                        <tr><td class="font-bold">Model</td><td class="font-mono">${esc(x.model || '')}</td></tr>
                        <tr><td class="font-bold">Task</td><td>${esc(x.task || '')}</td></tr>
                        <tr><td class="font-bold">Score</td><td class="font-mono">${x.final_score == null ? '-' : Number(x.final_score).toFixed(3)}</td></tr>
                        <tr><td class="font-bold">Result</td><td>${x.final_success ? '<span class="badge badge-success">PASS</span>' : '<span class="badge badge-error">FAIL</span>'}</td></tr>
                        <tr><td class="font-bold">Repairs</td><td>${x.repair_count || 0}</td></tr>
                        <tr><td class="font-bold">Duration</td><td class="font-mono">${x.duration_s ? Number(x.duration_s).toFixed(0) + 's' : '—'}</td></tr>
                        <tr><td class="font-bold">Workdir</td><td class="font-mono text-xs truncate" title="${esc(x.workdir || '')}">${esc(x.workdir || '')}</td></tr>
                        ${crit ? '<tr><td class="font-bold">Critical failures</td><td>' + crit + '</td></tr>' : ''}
                        ${artifacts ? '<tr><td class="font-bold">Artifacts</td><td>' + artifacts + '</td></tr>' : ''}
                        ${x.error ? '<tr><td class="font-bold">Error</td><td class="text-red-600 text-xs">' + esc(x.error) + '</td></tr>' : ''}
                    </tbody></table>
                    <div class="mt-3"><span class="text-xs text-gray-500">Results folder (local filesystem)</span></div>
                </div></div>
            `;
            const container = document.getElementById('sandbox-task-runs-container');
            container.insertAdjacentHTML('afterend', '<div id="sandbox-task-detail">' + detailHtml + '</div>');
            document.getElementById('sandbox-task-detail').scrollIntoView({ behavior: 'smooth', block: 'start' });
        } catch (err) {
            UI.showToast('Failed to load run detail: ' + ((err && err.message) || err), 'error');
        }
    },

    applyFilters() {
        const model = document.getElementById('filter-model')?.value || '';
        const profile = document.getElementById('filter-profile')?.value || '';
        const status = document.getElementById('filter-status')?.value || '';

        this.state.filteredRuns = this.state.runs.filter(r => {
            if (model && r.model.id !== model) return false;
            if (profile && r.profile !== profile) return false;
            if (status && r.status !== status) return false;
            return true;
        });

        // Re-render table, then re-attach every handler that lived inside it.
        const container = document.getElementById('runs-table-container');
        container.innerHTML = this.renderRunsTable();
        this.attachBulkEvents();
    },

    async refresh() {
        await this.loadRuns();
        await this.loadDuels();
        this.state.filteredRuns = this.state.runs;
        this.render(); // full re-render: fresh nodes, single attachEvents
    },

    async reconcileStaleRuns() {
        const btn = document.getElementById('reconcile-runs');
        if (btn) btn.disabled = true;
        try {
            const preview = await API.reconcileRuns(false);
            const changed = (preview && preview.changed) || 0;
            if (!changed) {
                UI.showToast('No stale running runs found', 'info');
                return;
            }
            if (!window.confirm(`Mark ${changed} dead 'running' run(s) as interrupted? History and checkpoints are preserved.`)) {
                return;
            }
            const applied = await API.reconcileRuns(true);
            UI.showToast(`Reconciled ${(applied && applied.changed) || 0} stale run(s)`, 'success');
            await this.refresh();
        } catch (err) {
            UI.showToast((err && err.message) || 'Reconcile failed', 'error');
        } finally {
            if (btn) btn.disabled = false;
        }
    },

    async resumeAllPending() {
        const btn = document.getElementById('resume-all-pending');
        if (btn) btn.disabled = true;
        UI.showLoading('Resuming all unfinished runs...');
        try {
            // Finishable states: paused, partial_success, interrupted.
            // Live (running/resumed) and explicitly cancelled runs are left alone.
            const resumable = ['paused', 'partial_success', 'interrupted'];
            const pendingRuns = this.state.runs.filter(r => resumable.includes(r.status));
            if (!pendingRuns.length) {
                UI.hideLoading();
                UI.showToast('No unfinished runs to resume', 'info');
                if (btn) btn.disabled = false;
                return;
            }
            let successCount = 0;
            let errorCount = 0;
            for (const run of pendingRuns) {
                try {
                    await API.resumeRunFromCheckpoint(run.id);
                    successCount++;
                } catch (error) {
                    errorCount++;
                    console.error(`Failed to resume ${run.id}:`, error);
                }
            }
            UI.hideLoading();
            if (successCount > 0) {
                UI.showToast(`Resumed ${successCount} run(s)${errorCount ? `, ${errorCount} failed` : ''}`, 'success');
            } else {
                UI.showToast(`All ${errorCount} resume attempts failed`, 'error');
            }
            await this.refresh();
        } catch (error) {
            UI.hideLoading();
            UI.showToast(error.message || 'Resume all failed', 'error');
            if (btn) btn.disabled = false;
        }
    },
};

// readyState-safe boot: deferred modules may evaluate after DOMContentLoaded.
if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', () => HistoryPage.init());
} else {
    HistoryPage.init();
}