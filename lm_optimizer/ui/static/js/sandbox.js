// Model sandbox: text / html / scene duels. POST /api/sandbox, poll, render.
(function () {
    var kind = 'text';
    function el(id) { return document.getElementById(id); }
    function out(html) { el('sb-out').innerHTML = html; }
    function esc(s) {
        return String(s == null ? '' : s).replace(/[&<>"]/g, function (c) {
            return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c];
        });
    }

    // Exact sandbox registry. Artifacts are only ever read from disk for a
    // recorded run; the UI never creates or synthesises an output.
    var TASK_REGISTRY = [
        { id: 'company_website', kind: 'web', artifacts: ['index.html'] },
        { id: 'research_synthesis', kind: 'research', artifacts: [] },
        { id: 'blender_city', kind: 'blender', artifacts: ['scene.blend', 'preview.png'] },
        { id: 'blender_product', kind: 'blender', artifacts: ['scene.blend', 'preview.png'] },
        { id: 'cad_mounting_plate', kind: 'cad', artifacts: ['model.py', 'part.stl'] },
        { id: 'cad_shovel_handle', kind: 'cad', artifacts: ['model.py', 'part.stl'] },
        { id: 'cad_text_plate', kind: 'cad', artifacts: ['model.py', 'part.stl'] },
        { id: 'fusion_mounting_plate', kind: 'cad', artifacts: ['cad_session.txt', 'part.stl'] },
        { id: 'fusion_shovel_handle', kind: 'cad', artifacts: ['cad_session.txt', 'part.stl'] },
        { id: 'email_write', kind: 'text', artifacts: ['email.txt'] },
        { id: 'calendar_event', kind: 'text', artifacts: ['calendar.json'] },
        { id: 'minecraft_world', kind: 'web', artifacts: ['index.html'] },
        { id: 'language_puzzle', kind: 'text', artifacts: ['language.txt'] },
        { id: 'vision_describe', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_counting_coins', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_data_budget_chart', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_logic_penrose_triangle', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_ocr_prescription', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_objects_living_room', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_dense_market_street', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_dense_city_traffic', kind: 'vision', artifacts: ['description.txt'] },
        { id: 'vision_ui_confluence_page', kind: 'vision', artifacts: ['description.txt'] }
    ];

    // Reference-only frontier outputs. These live under benchmarks/ and are
    // served read-only; they are not sandbox runs on this hardware.
    var FRONTIER_REFS = [
        { provider: 'chatgpt', task: 'minecraft_world', path: 'compare/chatgpt/minecraft_world/index.html' },
        { provider: 'chatgpt', task: 'company_website', path: 'compare/chatgpt/company_website/index.html' },
        { provider: 'deepseek', task: 'minecraft_world', path: 'compare/deepseek/minecraft_world/index.html' },
        { provider: 'deepseek', task: 'company_website', path: 'compare/deepseek/company_website/index.html' },
        { provider: 'deepseek', task: 'deep_research_report', path: 'compare/deepseek/deep_research_report/index.html' },
        { provider: 'gemini', task: 'minecraft_world', path: 'compare/gemini/minecraft_world/index.html' },
        { provider: 'gemini', task: 'company_website', path: 'compare/gemini/company_website/index.html' },
        { provider: 'deepseek_agent', task: 'minecraft_world', path: 'deepseek_agent/minecraft_world/index.html' },
        { provider: 'deepseek_agent', task: 'web_dashboard', path: 'deepseek_agent/web_dashboard/index.html' },
        { provider: 'deepseek_agent', task: 'company_website', path: 'deepseek_agent/company_website/index.html' },
        { provider: 'deepseek_agent', task: 'deep_research_report', path: 'deepseek_agent/deep_research_report/index.html' },
        { provider: 'deepseek_agent', task: 'blender_city', path: 'deepseek_agent/blender_city/build_scene.py' }
    ];

    function fileUrl(p) { return '/api/sandbox/files?file_path=' + encodeURIComponent(String(p).replace(/\\/g, '/')); }
    function runRel(workdir, name) {
        var base = String(workdir || '').replace(/\\/g, '/').replace(/^results[\\/](sandbox|bakeoff)[\\/]/, '');
        return base ? base.replace(/\/$/, '') + '/' + name : name;
    }
    function registryFor(task) {
        for (var i = 0; i < TASK_REGISTRY.length; i++) if (TASK_REGISTRY[i].id === task) return TASK_REGISTRY[i];
        return null;
    }

    document.querySelectorAll('.sb-kind').forEach(function (b) {
        b.addEventListener('click', function () {
            kind = b.dataset.kind;
            document.querySelectorAll('.sb-kind').forEach(function (x) {
                x.classList.toggle('btn-primary', x === b);
                x.classList.toggle('btn-outline', x !== b);
            });
            renderPresets();
        });
    });

    var PRESETS = {
        text: [
            { label: 'Hash-table explainer', prompt: 'Write a concise explanation of how a hash table works in 3-4 sentences.' },
            { label: 'find_duplicates coding', prompt: 'Write a Python function `find_duplicates(nums: list[int]) -> list[int]` that returns all duplicate integers in a list: O(n) time, O(1) extra space (excluding output), handle negatives, ascending order. Only the function definition with docstring.' },
        ],
        html: [
            { label: 'Coffee landing page', prompt: 'Build a small responsive landing page for a fictional coffee shop: hero header, three feature cards, footer. Single self-contained HTML file, embedded CSS, clean modern look.' },
            { label: 'Todo app', prompt: 'Build a functional single-file todo app: add, toggle and delete tasks with localStorage persistence. Embedded CSS and vanilla JavaScript, no frameworks.' },
        ],
        scene: [
            // A free-text duel demo, not the scored benchmark: this path does
            // not inject the texture atlas, so it keeps its own self-contained
            // brief. The canonical benchmark prompt lives in sandbox_lab.py.
            { label: 'Voxel island demo (duel)', prompt: null },
            { label: 'Simple spinner', prompt: 'Build a single self-contained HTML file with one slowly rotating 3D cube (Three.js via CDN), dark background, nothing else.' },
        ],
    };
    PRESETS.scene[0].prompt = 'Act as an expert frontend engineer, WebGL specialist, and 3D game developer. '
        + 'Generate a complete, production-grade, single-file HTML page containing a mini-3D voxel game render '
        + 'inspired by "Minecraft Skyblock" using Three.js. Self-contained in one code block, no placeholders, '
        + 'no omissions. HTML5 boilerplate, Three.js via reliable public CDN (cdnjs or unpkg), CSS reset, '
        + 'canvas 100% viewport, dark background. Floating island of individual colored voxels '
        + '(BoxGeometry + MeshStandardMaterial or Basic for performance): green grass top layer, brown/grey '
        + 'dirt-stone under-layers, semi-transparent blue water in a carved recess, minimalist voxel oak tree '
        + '(brown trunk, green foliage) on the grass. Camera: OrbitControls from CDN if safe, else smooth '
        + 'automatic 360-degree orbit. Lights: AmbientLight plus DirectionalLight with shadows. '
        + 'Performance: grouped meshes, requestAnimationFrame 60 FPS loop, dynamic resize handling, vanilla JS only. '
        + 'Output only the complete HTML code, starting directly with <!DOCTYPE html>.';

    // Initialise AFTER PRESETS exists: calling renderPresets() earlier threw
    // a TypeError and aborted the whole script (no presets, no run handler).
    renderPresets();
    var firstKind = document.querySelector('.sb-kind');
    if (firstKind) {
        firstKind.classList.add('btn-primary');
        firstKind.classList.remove('btn-outline');
    }

    function renderPresets() {
        var box = el('sb-presets');
        box.innerHTML = '';
        (PRESETS[kind] || []).forEach(function (p) {
            var b = document.createElement('button');
            b.className = 'btn btn-outline btn-sm';
            b.textContent = p.label;
            b.addEventListener('click', function () { el('sb-prompt').value = p.prompt; });
            box.appendChild(b);
        });
    }

    function toTextFallback(select) {
        var input = document.createElement('input');
        input.id = select.id;
        input.className = select.className;
        input.placeholder = 'model id (list failed to load)';
        select.replaceWith(input);
    }

    async function loadModels() {
        try {
            var r = await fetch('/api/models');
            if (!r.ok) throw new Error('HTTP ' + r.status);
            var j = await r.json();
            var models = j.models || [];
            if (!models.length) throw new Error('no models');
            ['sb-a', 'sb-b'].forEach(function (id) {
                var sel = el(id);
                sel.innerHTML = '';
                models.forEach(function (m, i) {
                    var o = document.createElement('option');
                    o.value = m.id;
                    o.textContent = m.name || m.id;
                    sel.appendChild(o);
                });
                sel.selectedIndex = id === 'sb-b' ? Math.min(1, models.length - 1) : 0;
            });
        } catch (e) {
            toTextFallback(el('sb-a'));
            toTextFallback(el('sb-b'));
            out('<p class="text-sm text-yellow-700">Model list failed to load — type model IDs manually. (' + esc((e && e.message) || e) + ')</p>');
        }
    }
    loadModels();

    async function poll(id) {
        var started = Date.now();
        var consecutiveErrors = 0;
        for (var i = 0; i < 180; i++) {
            // Elapsed-time visibility: a 9-minute wait must not look frozen.
            try {
                if (typeof out === 'function' && i > 0) {
                    var secs = Math.round((Date.now() - started) / 1000);
                    out('<p class="text-xs text-gray-500">Duel running — ' + secs + ' s elapsed, polling…</p>');
                }
            } catch (e) { /* progress UI is best-effort */ }
            var r;
            try {
                r = await fetch('/api/sandbox/' + encodeURIComponent(id));
            } catch (e) {
                consecutiveErrors += 1;
                if (consecutiveErrors >= 5) throw new Error('Connection lost while waiting for duel');
                await new Promise(function (res) { setTimeout(res, 3000); });
                continue;
            }
            if (!r.ok) {
                consecutiveErrors += 1;
                if (consecutiveErrors >= 5) throw new Error('HTTP ' + r.status + ' while waiting for duel');
                await new Promise(function (res) { setTimeout(res, 3000); });
                continue;
            }
            consecutiveErrors = 0;
            var j = await r.json();
            if (j.status === 'done') return j;
            if (j.status === 'failed') throw new Error(j.error || 'sandbox failed');
            await new Promise(function (res) { setTimeout(res, 3000); });
        }
        throw new Error('Timed out waiting for duel result');
    }

    function fileBlock(side, label, base) {
        if (!side || !side.ok || !side.file_path) {
            return '<h4 class="font-bold">' + label + '</h4>'
                + '<p class="text-red-600 text-sm">' + esc((side && side.error) || 'failed') + '</p>';
        }
        // The file-serving endpoint is under /api; path-style URLs 404.
        var rel = String(side.file_path).replace(/\\/g, '/');
        if (!/[.](html|htm)$/i.test(rel)) rel += '/index.html';
        var url = '/api/sandbox/files?file_path=' + encodeURIComponent(rel);
        return '<h4 class="font-bold">' + label + ' <span class="text-xs font-normal text-gray-500">'
            + esc(side.tok_s ? side.tok_s.toFixed(1) + ' tok/s' : '') + '</span></h4>'
            + '<p class="text-xs font-mono text-gray-500">results/sandbox/' + esc(side.file_path) + '</p>'
            + '<p class="mt-1"><a class="underline text-blue-600" target="_blank" rel="noopener" href="' + url + '">Open index.html</a></p>'
            + '<iframe sandbox="allow-scripts" src="' + url + '" class="w-full mt-2 border rounded" style="height:420px" title="' + label + ' preview"></iframe>'
            + (base ? '' : '');
    }

    el('sb-run').addEventListener('click', async function () {
        try {
            var a = (el('sb-a').value || '').trim();
            var b = (el('sb-b').value || '').trim();
            var p = (el('sb-prompt').value || '').trim();
            if (!a || !b) throw new Error('Both model A and B are required');
            if (a === b) throw new Error('Model A and Model B must be different');
            if (!p) throw new Error('Prompt is required');
            out('<p class="text-sm">Duel running: A first, unload, then B...</p>');
            var r = await fetch('/api/sandbox', {
                method: 'POST', headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ model_a: a, model_b: b, prompt: p, kind: kind }),
            });
            if (!r.ok) {
                var e = await r.json().catch(function () { return {}; });
                throw new Error((e && e.detail) || ('HTTP ' + r.status));
            }
            var started = await r.json();
            var done = await poll(started.job_id);
            var d = done.result || {};
            var head = '<h3 class="font-bold">Done'
                + (d.faster && d.faster !== 'draw' ? ' — ' + esc(d.faster) + ' was faster' : d.faster === 'draw' ? ' — tie' : '')
                + '</h3>';
            if (kind === 'text') {
                out(head + '<div class="grid md:grid-cols-2 gap-4 mt-2">'
                    + '<div><h4 class="font-bold">A: ' + esc(d.model_a) + '</h4>'
                    + '<p class="text-xs text-gray-500">' + esc(d.side_a.tok_s ? d.side_a.tok_s.toFixed(1) + ' tok/s' : (d.side_a.error || '')) + '</p>'
                    + '<pre class="font-mono text-xs bg-gray-50 p-2 rounded overflow-auto max-h-96 mt-1">' + esc(d.side_a.text || d.side_a.error || '') + '</pre></div>'
                    + '<div><h4 class="font-bold">B: ' + esc(d.model_b) + '</h4>'
                    + '<p class="text-xs text-gray-500">' + esc(d.side_b.tok_s ? d.side_b.tok_s.toFixed(1) + ' tok/s' : (d.side_b.error || '')) + '</p>'
                    + '<pre class="font-mono text-xs bg-gray-50 p-2 rounded overflow-auto max-h-96 mt-1">' + esc(d.side_b.text || d.side_b.error || '') + '</pre></div>'
                    + '</div>');
            } else {
                out(head + '<div class="grid md:grid-cols-2 gap-4 mt-2">'
                    + '<div>' + fileBlock(d.side_a, 'A: ' + esc(d.model_a)) + '</div>'
                    + '<div>' + fileBlock(d.side_b, 'B: ' + esc(d.model_b)) + '</div>'
                    + '</div>');
            }
        } catch (e) {
            out('<p class="text-red-600 text-sm">Error: ' + esc((e && e.message) || e) + '</p>');
        }
    });
    // --- Sandbox history, grouped per model -------------------------------
    var historyRuns = [];
    var pinnedRun = null;
    var expandedModel = null;
    var openTask = null;
    var selectedRun = null;
    var expandIds = {};
    var fromVision = false;   // a single image was opened from the Vision group

    function badge(ok, text) {
        return '<span class="badge ' + (ok ? 'badge-success' : 'badge-error') + '">' + text + '</span>';
    }

    function resultBadge(x) {
        if ((x.status || 'measured') === 'not_measured') {
            return '<span class="badge badge-warning">NOT MEASURED</span>';
        }
        return x.final_success ? badge(true, 'PASS') : badge(false, 'FAIL');
    }

    function scoreText(x) {
        return x.final_score == null ? '-' : Number(x.final_score).toFixed(2);
    }

    // Count a run only when it was actually measured; not_measured rows must
    // not drag a model's pass rate down (Claude review, data integrity).
    function passFail(runs) {
        var pass = 0, fail = 0, skip = 0;
        runs.forEach(function (x) {
            if ((x.status || 'measured') === 'not_measured') { skip++; return; }
            if (x.final_success) pass++; else fail++;
        });
        return { pass: pass, fail: fail, skip: skip };
    }

    function groupRuns(runs) {
        var models = {};
        runs.forEach(function (x, idx) {
            var name = x.model || 'unknown';
            if (!models[name]) {
                models[name] = { model: name, runs: [], last: '', best: null, bestTask: '' };
            }
            var group = models[name];
            group.runs.push({ index: idx, run: x });
            if ((x.ts || '') > group.last) group.last = x.ts || '';
            if (x.final_score != null && (group.best == null || x.final_score > group.best)) {
                group.best = x.final_score;
                group.bestTask = x.task || '';
            }
        });
        return Object.keys(models).map(function (k) { return models[k]; }).sort(function (a, b) {
            return (b.last || '').localeCompare(a.last || '');
        });
    }

    // Lightweight, dependency-free pass-rate bar chart (pure HTML/CSS).
    function renderPassRateChart(runs) {
        var groups = groupRuns(runs);
        if (!groups.length) return '';
        var max = 1;
        var rows = groups.map(function (g) {
            var pf = passFail(g.runs.map(function (r) { return r.run; }));
            return { model: g.model, pf: pf };
        });
        rows.forEach(function (r) { max = Math.max(max, r.pf.pass + r.pf.fail); });
        return '<div class="card-body border-b">'
            + '<h3 class="text-sm font-semibold mb-2">Pass rate by model</h3>'
            + '<div class="space-y-1">'
            + rows.map(function (r) {
                var total = r.pf.pass + r.pf.fail;
                var pct = total ? Math.round(100 * r.pf.pass / total) : 0;
                var width = total ? Math.round(100 * total / max) : 0;
                return '<div class="flex items-center gap-2">'
                    + '<div class="font-mono text-xs truncate" style="width:38%" title="' + esc(r.model) + '">'
                    + esc(r.model) + '</div>'
                    + '<div style="flex:1;background:#eef1f5;border-radius:4px;height:14px;overflow:hidden;display:flex">'
                    + '<div title="' + r.pf.pass + ' passed" style="width:' + (width * pct / 100) + '%;background:#16a34a;height:100%"></div>'
                    + '<div title="' + r.pf.fail + ' failed" style="width:' + (width * (100 - pct) / 100) + '%;background:#dc2626;height:100%"></div>'
                    + '</div>'
                    + '<div class="font-mono text-xs" style="width:11%;text-align:right">'
                    + pct + '% <span class="text-gray-400">(' + r.pf.pass + '/' + total + ')</span></div>'
                    + '</div>';
            }).join('')
            + '</div><p class="text-xs text-gray-500 mt-2">Green = passed, red = failed. Bars are scaled '
            + 'to the model with the most runs; not-measured runs are excluded.</p>'
            + '</div>';
    }

    function originOf(run) {
        return (run.origin || 'local') === 'frontier' ? 'frontier' : 'local';
    }

    // Each entry is addressed by its stable run_id, because a prune (or a new
    // run) shifts the numeric positions of the newest-first list.
    function runsFor(origin, model, task) {
        return historyRuns.map(function (x, idx) {
            return { id: x.run_id || String(idx), run: x };
        })
            .filter(function (r) {
                if (originOf(r.run) !== origin) return false;
                if ((r.run.model || 'unknown') !== model) return false;
                return task == null || (r.run.task || 'unknown') === task;
            })
            .sort(function (a, b) {
                return (b.run.ts || '').localeCompare(a.run.ts || '');
            });
    }

    // Vision tasks are many separate images but should read as one "Vision"
    // test in the UI, with each image still viewable on its own.
    function isVisionTask(name) { return /^vision_/.test(name || ''); }

    function visionLabel(name) {
        return String(name || '').replace(/^vision_/, '')
            .replace(/_/g, ' ')
            .replace(/\b\w/g, function (c) { return c.toUpperCase(); });
    }

    function tasksOf(origin, model) {
        var byTask = {};
        runsFor(origin, model).forEach(function (r) {
            var name = r.run.task || 'unknown';
            if (!byTask[name]) byTask[name] = [];
            byTask[name].push(r);
        });
        var groups = [];
        var visionSubs = [];
        Object.keys(byTask).sort().forEach(function (name) {
            var entry = { task: name, label: name, runs: byTask[name] };
            if (isVisionTask(name)) {
                entry.label = visionLabel(name);
                visionSubs.push(entry);
            } else {
                entry.vision = false;
                groups.push(entry);
            }
        });
        if (visionSubs.length) {
            var allVisionRuns = [];
            visionSubs.forEach(function (s) { allVisionRuns = allVisionRuns.concat(s.runs); });
            groups.push({
                task: 'Vision',
                label: 'Vision',
                vision: true,
                runs: allVisionRuns,
                subTasks: visionSubs,
            });
        }
        return groups.sort(function (a, b) {
            return String(a.label).localeCompare(String(b.label));
        });
    }

    function modelDomId(key) {
        return expandIds[key] || ('sb-expand-' + String(key || '').replace(/[^a-z0-9]+/gi, '_'));
    }

    function renderTable(runs, origin, title) {
        if (!runs.length) return '';
        var groups = groupRuns(runs);
        var note = origin === 'frontier'
            ? '<p class="text-xs text-gray-500 mb-2">Scored from API output, not measured on this hardware.</p>'
            : '<p class="text-xs text-gray-500 mb-2">' + runs.length + ' local run(s) on this machine.</p>';
        return '<h3 class="text-sm font-semibold mt-4 mb-1">' + esc(title) + '</h3>' + note
            + '<div class="table-container"><table class="table"><thead><tr>'
            + '<th>Model</th><th>Runs</th><th>Tests</th><th>Pass / Fail</th><th>Best</th><th>Last run</th><th></th>'
            + '</tr></thead><tbody>'
            + groups.map(function (g, groupIndex) {
                var key = origin + '::' + g.model;
                expandIds[key] = 'sb-expand-' + origin + '-' + groupIndex;
                var tasks = tasksOf(origin, g.model);
                var open = expandedModel === key;
                var apiBadge = origin === 'frontier'
                    ? ' <span class="badge badge-warning">API</span>'
                    : '';
                var pf = passFail(g.runs.map(function (r) { return r.run; }));
                return '<tr class="history-model' + (open ? ' is-open' : '') + '" data-model="'
                    + esc(g.model) + '" data-origin="' + origin + '" data-key="' + esc(key)
                    + '" tabindex="0" role="button" aria-expanded="' + (open ? 'true' : 'false')
                    + '" style="cursor:pointer">'
                    + '<td class="font-mono text-xs"><span class="sb-chevron mr-1 text-gray-400">'
                    + (open ? '▾' : '▸') + '</span>' + esc(g.model) + apiBadge + '</td>'
                    + '<td class="font-mono">' + g.runs.length + '</td>'
                    + '<td class="font-mono">' + tasks.length + '</td>'
                    + '<td><span class="badge badge-success">' + pf.pass + '</span> / '
                    + '<span class="badge badge-error">' + pf.fail + '</span>'
                    + (pf.skip ? ' <span class="text-xs text-gray-400" title="not measured">+' + pf.skip + ' n/m</span>' : '')
                    + '</td>'
                    + '<td>' + (g.best == null ? '-' : scoreText({ final_score: g.best })
                        + ' <span class="text-xs text-gray-500">' + esc(g.bestTask) + '</span>') + '</td>'
                    + '<td class="font-mono text-xs">' + esc(g.last || '') + '</td>'
                    + '<td class="text-right text-gray-400">' + (open ? '▾' : '▸') + '</td>'
                    + '</tr>'
                    + '<tr class="sb-expand-row" data-origin="' + origin + '" data-model="'
                    + esc(g.model) + '"><td colspan="7" class="p-0">'
                    + '<div class="sb-expand" id="' + modelDomId(key) + '"></div></td></tr>';
            }).join('')
            + '</tbody></table></div>';
    }

    function renderHistory() {
        var box = el('sb-runs');
        if (!historyRuns.length) {
            box.innerHTML = '<p class="text-sm text-gray-500">No sandbox task runs yet. Run one with '
                + '<code>python -m lm_optimizer.cli.main lab sandbox --task company_website --model &lt;model&gt;</code></p>';
            return;
        }
        var localRuns = historyRuns.filter(function (x) { return originOf(x) === 'local'; });
        var frontierRuns = historyRuns.filter(function (x) { return originOf(x) === 'frontier'; });
        expandIds = {};
        var allPf = passFail(historyRuns);
        var localPf = passFail(localRuns);
        box.innerHTML = '<p class="text-xs text-gray-500 mb-2">' + historyRuns.length + ' run(s): '
            + localRuns.length + ' local, ' + frontierRuns.length
            + ' frontier · <strong>' + allPf.pass + ' passed</strong> / <strong>' + allPf.fail
            + ' failed</strong> overall (' + localPf.pass + '/' + localPf.fail + ' on this hardware). '
            + 'Click a model to expand its tests.</p>'
            + renderPassRateChart(localRuns)
            + renderTable(localRuns, 'local', 'Local models (this hardware)')
            + renderPassRateChart(frontierRuns)
            + renderTable(frontierRuns, 'frontier', 'Frontier (API) — not measured on this hardware')
            + frontierReferencesHtml();

        Array.prototype.forEach.call(box.querySelectorAll('tr.history-model'), function (row) {
            function toggle() {
                var key = row.dataset.key;
                expandedModel = expandedModel === key ? null : key;
                openTask = null;
                fromVision = false;
                selectedRun = null;
                renderHistory();
                var reopened = document.querySelector('tr.history-model.is-open');
                if (reopened) reopened.focus();
            }
            row.addEventListener('click', toggle);
            row.addEventListener('keydown', function (event) {
                if (event.key === 'Enter' || event.key === ' ') {
                    event.preventDefault();
                    toggle();
                }
            });
        });
        renderExpansion();
    }

    function renderExpansion() {
        if (!expandedModel) return;
        var separator = expandedModel.indexOf('::');
        if (separator < 0) return;
        var origin = expandedModel.slice(0, separator);
        var model = expandedModel.slice(separator + 2);
        var container = document.getElementById(modelDomId(expandedModel));
        if (!container) return;
        if (openTask === 'Vision') renderVisionGroup(container, origin, model);
        else if (openTask) renderTaskDetail(container, origin, model, openTask);
        else renderTaskList(container, origin, model);
    }

    // One card per image, each opening its own run detail (outputs separately).
    function renderVisionGroup(container, origin, model) {
        var group = null;
        tasksOf(origin, model).forEach(function (g) { if (g.vision) group = g; });
        if (!group) { openTask = null; renderExpansion(); return; }
        container.innerHTML = '<div class="p-3 bg-gray-50 border-t">'
            + '<div class="flex items-center gap-2 mb-2">'
            + '<button class="btn btn-outline btn-sm" id="sb-vision-back">← Back to tests</button>'
            + '<h4 class="font-bold">Vision</h4>'
            + '<span class="text-xs text-gray-500">' + group.subTasks.length + ' images</span>'
            + '</div>'
            + '<div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-2">'
            + group.subTasks.map(function (s) {
                var top = s.runs[0] && s.runs[0].run;
                var thumb = '';
                return '<div class="border rounded bg-white p-2 flex flex-col gap-1">'
                    + '<div class="font-mono text-xs font-semibold">' + esc(s.label) + '</div>'
                    + '<div class="flex items-center gap-2">' + resultBadge(top || {})
                    + '<span class="text-xs text-gray-500">' + s.runs.length + ' run(s)</span></div>'
                    + (thumb || '')
                    + '<button class="btn btn-outline btn-sm mt-1 view-vision-image" data-task="'
                    + esc(s.task) + '">View image</button>'
                    + '</div>';
            }).join('')
            + '</div></div>';
        var back = document.getElementById('sb-vision-back');
        if (back) back.addEventListener('click', function () {
            openTask = null; fromVision = false; renderExpansion();
        });
        Array.prototype.forEach.call(container.querySelectorAll('.view-vision-image'), function (b) {
            b.addEventListener('click', function () {
                openTask = b.dataset.task;
                fromVision = true;
                selectedRun = null;
                renderExpansion();
            });
        });
    }

    function renderTaskList(container, origin, model) {
        var tasks = tasksOf(origin, model);
        container.innerHTML = '<div class="p-3 bg-gray-50 border-t">'
            + '<table class="table"><thead><tr>'
            + '<th>Test</th><th>Result</th><th>Score</th><th>Date</th><th>Runs</th><th></th>'
            + '</tr></thead><tbody>'
            + tasks.map(function (t) {
                var latest = t.runs[0].run;
                var resultCell;
                if (t.vision) {
                    // One row for the whole Vision suite: how many images passed.
                    var pass = 0, fail = 0;
                    t.subTasks.forEach(function (s) {
                        var top = s.runs[0] && s.runs[0].run;
                        if (top && (top.status || 'measured') === 'not_measured') return;
                        if (top && top.final_success) pass++; else fail++;
                    });
                    resultCell = '<span class="badge badge-success">' + pass + ' pass</span> '
                        + '<span class="badge badge-error">' + fail + ' fail</span>';
                } else {
                    resultCell = resultBadge(latest);
                }
                return '<tr class="sb-test-row" data-task="' + esc(t.task) + '">'
                    + '<td class="font-mono text-xs">' + esc(t.label)
                    + (t.vision ? ' <span class="badge badge-info">' + t.subTasks.length + ' images</span>' : '') + '</td>'
                    + '<td>' + resultCell + '</td>'
                    + '<td class="font-mono">' + (t.vision ? '-' : scoreText(latest)) + '</td>'
                    + '<td class="font-mono text-xs">' + esc(latest.ts || '') + '</td>'
                    + '<td class="font-mono" title="' + t.runs.length + ' run(s) of this test">' + t.runs.length + '</td>'
                    + '<td class="text-right"><button class="btn btn-outline btn-sm view-test" data-task="'
                    + esc(t.task) + '">View</button></td>'
                    + '</tr>';
            }).join('')
            + '</tbody></table></div>';

        Array.prototype.forEach.call(container.querySelectorAll('.view-test'), function (button) {
            button.addEventListener('click', function (event) {
                event.stopPropagation();
                openTask = button.dataset.task;
                fromVision = false;
                selectedRun = null;
                renderExpansion();
            });
        });
    }

    function renderTaskDetail(container, origin, model, task) {
        var list = runsFor(origin, model, task);
        if (!list.length) {
            openTask = fromVision ? 'Vision' : null;
            renderExpansion();
            return;
        }
        var selected = null;
        list.forEach(function (r) { if (r.id === selectedRun) selected = r; });
        if (!selected) selected = list[0];
        selectedRun = selected.id;

        var picker = list.length > 1
            ? '<select class="run-picker form-select text-xs" aria-label="Choose a run of this test">'
                + list.map(function (r) {
                    var key = (r.run.run_key || 'legacy').slice(0, 10);
                    var settings = r.run.settings || {};
                    var kv = settings.kv_quant ? 'kv ' + settings.kv_quant + ' · ' : '';
                    return '<option value="' + esc(r.id) + '"'
                        + (r.id === selected.id ? ' selected' : '') + '>'
                        + esc((r.run.ts || '') + ' · ' + scoreText(r.run) + ' · ' + kv + key) + '</option>';
                }).join('')
                + '</select>'
            : '';

        var pinBtn = pinnedRun === selected.id
            ? '<button class="btn btn-outline btn-sm" id="sb-unpin">Unpin</button>'
            : '<button class="btn btn-outline btn-sm" id="sb-pin">Pin</button>';
        var compareBtn = (pinnedRun != null && pinnedRun !== selected.id)
            ? '<button class="btn btn-outline btn-sm" id="sb-compare">Compare with pinned</button>'
            : '';

        var heading = fromVision ? visionLabel(task) : task;
        container.innerHTML = '<div class="p-3 bg-gray-50 border-t">'
            + '<div class="flex flex-wrap items-center justify-between gap-2 mb-2">'
            + '<div class="flex items-center gap-2">'
            + '<button class="btn btn-outline btn-sm" id="sb-back-to-tests">← Back to '
            + (fromVision ? 'Vision' : 'tests') + '</button>'
            + '<h4 class="font-bold">' + esc(heading) + '</h4>'
            + '<span class="text-xs text-gray-500">' + list.length + ' run(s)</span>'
            + '</div><div class="flex items-center gap-2">' + picker + pinBtn + compareBtn
            + '<button class="btn btn-outline btn-sm" id="sb-open-popup" title="Open in a full-screen popup">⤢ Popup</button>'
            + '</div>'
            + '</div><div id="sb-run-detail"><p class="text-sm text-gray-500">Loading run...</p></div></div>';

        el('sb-back-to-tests').addEventListener('click', function () {
            if (fromVision) {
                openTask = 'Vision';
                fromVision = false;
            } else {
                openTask = null;
            }
            selectedRun = null;
            renderExpansion();
        });
        if (el('sb-open-popup')) {
            el('sb-open-popup').addEventListener('click', function () {
                openDetailPopup(selected.id, heading);
            });
        }
        if (el('sb-pin')) {
            el('sb-pin').addEventListener('click', function () {
                pinnedRun = selected.id;
                renderExpansion();
            });
        }
        if (el('sb-unpin')) {
            el('sb-unpin').addEventListener('click', function () {
                pinnedRun = null;
                renderExpansion();
            });
        }
        if (el('sb-compare')) {
            el('sb-compare').addEventListener('click', function () {
                showCompareRuns(container, pinnedRun, selected.id);
            });
        }
        var pick = container.querySelector('.run-picker');
        if (pick) {
            pick.addEventListener('change', function () {
                selectedRun = pick.value;
                renderExpansion();
            });
        }

        loadRunDetail(selected.id);
    }

    var detailRequest = 0;

    async function loadRunDetail(runId) {
        var host = el('sb-run-detail');
        if (!host) return;
        var request = ++detailRequest;
        try {
            var r = await fetch('/api/sandbox/run-id/' + encodeURIComponent(runId));
            if (!r.ok) throw new Error('HTTP ' + r.status);
            var x = await r.json();
            if (request !== detailRequest) return;  // a newer pick won
            host.innerHTML = runDetailHtml(x);
            loadDiskFiles(host, x);
        } catch (e) {
            if (request !== detailRequest) return;
            host.innerHTML = '<p class="text-sm text-red-600">Failed to load run detail: '
                + esc((e && e.message) || e) + '</p>'
                + '<button class="btn btn-outline btn-sm mt-2" id="sb-detail-retry">Retry</button>';
            var retry = el('sb-detail-retry');
            if (retry) {
                retry.addEventListener('click', function () { loadRunDetail(runId); });
            }
        }
    }

    // Full-screen popup for the run detail: a better view experience than the
    // cramped inline expansion, with a click-to-dismiss backdrop and Esc.
    async function openDetailPopup(runId, heading) {
        var overlay = document.getElementById('sb-detail-modal');
        if (!overlay) {
            overlay = document.createElement('div');
            overlay.id = 'sb-detail-modal';
            overlay.style.cssText = 'position:fixed;inset:0;z-index:9999;display:none;'
                + 'align-items:flex;justify-content:center;background:rgba(15,17,21,.75);padding:16px';
            document.body.appendChild(overlay);
            overlay.addEventListener('click', function (e) {
                if (e.target === overlay) closeDetailPopup();
            });
            document.addEventListener('keydown', function (e) {
                if (e.key === 'Escape') closeDetailPopup();
            });
        }
        overlay.innerHTML = '<div style="background:#fff;border-radius:10px;max-width:1100px;width:100%;'
            + 'max-height:94vh;overflow:auto;box-shadow:0 20px 60px rgba(0,0,0,.5)">'
            + '<div style="position:sticky;top:0;background:#fff;border-bottom:1px solid #e5e7eb;'
            + 'padding:10px 16px;display:flex;align-items:center;justify-content:space-between;z-index:1">'
            + '<strong id="sb-modal-title">Run detail</strong>'
            + '<button class="btn btn-outline btn-sm" id="sb-modal-close">✕ Close</button></div>'
            + '<div id="sb-modal-body" style="padding:16px"><p class="text-sm text-gray-500">Loading…</p></div></div>';
        overlay.style.display = 'flex';
        document.getElementById('sb-modal-title').textContent = heading || 'Run detail';
        document.getElementById('sb-modal-close').addEventListener('click', closeDetailPopup);
        var body = document.getElementById('sb-modal-body');
        try {
            var r = await fetch('/api/sandbox/run-id/' + encodeURIComponent(runId));
            if (!r.ok) throw new Error('HTTP ' + r.status);
            var x = await r.json();
            body.innerHTML = runDetailHtml(x);
        } catch (e) {
            body.innerHTML = '<p class="text-sm text-red-600">Failed to load run detail: '
                + esc((e && e.message) || e) + '</p>';
        }
    }

    function closeDetailPopup() {
        var overlay = document.getElementById('sb-detail-modal');
        if (overlay) overlay.style.display = 'none';
    }

    function runDetailHtml(x) {
        var settings = x.settings || {};
        var loadBits = [];
        if (settings.kv_quant) loadBits.push('KV ' + settings.kv_quant);
        if (settings.threads) loadBits.push('threads ' + settings.threads);
        if (settings.context_length) loadBits.push('ctx ' + settings.context_length);
        var loadRow = loadBits.length
            ? '<tr><td class="font-bold">Load</td><td class="font-mono text-xs">'
                + esc(loadBits.join(' · ')) + '</td></tr>'
            : '';
        var crit = (x.critical_failures || []).length
            ? '<ul class="text-xs text-red-600 mt-1">'
                + (x.critical_failures || []).map(function (c) { return '<li>' + esc(c) + '</li>'; }).join('')
                + '</ul>'
            : '';
        var failing = [];
        (x.attempts || []).forEach(function (a) {
            (a.failing_checks || []).forEach(function (f) { failing.push(f); });
        });
        failing = failing.filter(function (v, i, arr) { return arr.indexOf(v) === i; });
        var failingHtml = failing.length
            ? '<ul class="text-xs text-red-600 mt-1">'
                + failing.map(function (f) { return '<li>' + esc(f) + '</li>'; }).join('')
                + '</ul>'
            : '<span class="text-xs text-gray-500">none</span>';
        var artifacts = (x.artifacts || []).length
            ? '<ul class="text-xs text-gray-600 mt-1">'
                + (x.artifacts || []).map(function (a) { return '<li>' + esc(a) + '</li>'; }).join('')
                + '</ul>'
            : '<span class="text-xs text-gray-500">no artifact for this run</span>';
        var registered = registryFor(x.task);
        var registryRow = registered
            ? '<tr><td class="font-bold">Task type</td><td class="font-mono">' + esc(registered.kind)
                + '</td></tr><tr><td class="font-bold">Expected files</td><td class="font-mono text-xs">'
                + (registered.artifacts.length ? esc(registered.artifacts.join(', ')) : 'raw text + report') + '</td></tr>'
            : '';
        var originRow = '<tr><td class="font-bold">Origin</td><td>'
            + (originOf(x) === 'frontier'
                ? '<span class="badge badge-warning">frontier reference</span>'
                : '<span class="badge badge-success">local</span>') + '</td></tr>';
        var blend = x.blend_file
            ? '<tr><td class="font-bold">Blend file</td><td class="font-mono text-xs">' + esc(x.blend_file)
                + '<div class="text-gray-500">Open it directly in Blender.</div></td></tr>'
            : '';
        var groupKeys = Object.keys(x.score_groups || {});
        var groupsRow = groupKeys.length
            ? '<tr><td class="font-bold">Score groups</td><td>'
                + groupKeys.map(function (k) {
                    return '<span class="badge badge-info">' + esc(k) + ' '
                        + Number(x.score_groups[k]).toFixed(2) + '</span>';
                }).join(' ') + '</td></tr>'
            : '';

        return '<table class="table text-sm"><tbody>'
            + '<tr><td class="font-bold">Time</td><td>' + esc(x.ts || '') + '</td></tr>'
            + '<tr><td class="font-bold">Model</td><td class="font-mono">' + esc(x.model || '') + '</td></tr>'
            + '<tr><td class="font-bold">Task</td><td>' + esc(x.task || '') + '</td></tr>'
            + originRow + registryRow
            + '<tr><td class="font-bold">Score</td><td class="font-mono">' + scoreText(x) + '</td></tr>'
            + groupsRow
            + '<tr><td class="font-bold">Result</td><td>' + resultBadge(x) + '</td></tr>'
            + '<tr><td class="font-bold">Status</td><td>' + esc(x.status || 'measured') + '</td></tr>'
            + '<tr><td class="font-bold">Repairs</td><td>' + (x.repair_count || 0) + '</td></tr>'
            + '<tr><td class="font-bold">Duration</td><td class="font-mono">'
            + (x.duration_s ? Number(x.duration_s).toFixed(0) + 's' : '-') + '</td></tr>'
            + loadRow
            + '<tr><td class="font-bold">Workdir</td><td class="font-mono text-xs truncate" title="'
            + esc(x.workdir || '') + '">' + esc(x.workdir || '') + '</td></tr>'
            + blend
            + '<tr><td class="font-bold">Failing checks</td><td>' + failingHtml + '</td></tr>'
            + (crit ? '<tr><td class="font-bold">Critical failures</td><td>' + crit + '</td></tr>' : '')
            + (artifacts ? '<tr><td class="font-bold">Artifacts</td><td>' + artifacts + '</td></tr>' : '')
            + (x.error ? '<tr><td class="font-bold">Error</td><td class="text-red-600 text-xs">'
                + esc(x.error) + '</td></tr>' : '')
            + '</tbody></table>'
            + '<div class="mt-4"><h4 class="font-bold">Preview</h4>'
            + ((x.artifacts || []).length
                ? (x.artifacts || []).map(function (a) {
                    var safeRel = runRel(x.workdir, a);
                    if (/[.](html|htm)$/i.test(a)) {
                        return '<div class="mt-2 border rounded p-2">'
                            + '<div class="flex items-center justify-between mb-1">'
                            + '<span class="font-mono text-xs">' + esc(a) + '</span>'
                            + '<button type="button" class="btn btn-outline btn-sm sb-open-preview" data-url="'
                            + esc(fileUrl(safeRel)) + '">Open preview</button></div>'
                            + '<iframe sandbox="allow-scripts" src="' + esc(fileUrl(safeRel)) + '"'
                            + ' class="w-full border rounded" style="height:520px" title="'
                            + esc(a) + ' preview"></iframe></div>';
                    }
                    if (/[.](png|jpg|jpeg|gif|webp)$/i.test(a)) {
                        return '<figure class="mt-2 inline-block align-top mr-2 mb-2 border rounded p-1 bg-white">'
                            + '<a href="/api/sandbox/image?file_path=' + encodeURIComponent(safeRel) + '" target="_blank" rel="noopener">'
                            + '<img src="/api/sandbox/image?file_path=' + encodeURIComponent(safeRel) + '"'
                            + ' alt="' + esc(a) + '" loading="lazy"'
                            + ' style="max-height:150px;max-width:220px;display:block"></a>'
                            + '<figcaption class="text-xs text-gray-500 mt-1 truncate" style="max-width:220px" title="'
                            + esc(a) + '">' + esc(a) + '</figcaption></figure>';
                    }
                    if (/[.](py|js|txt|json|md|log)$/i.test(a)) {
                        return '<details class="mt-2"><summary class="text-sm font-semibold cursor-pointer">'
                            + esc(a) + '</summary>'
                            + '<iframe src="' + esc(fileUrl(safeRel)) + '"'
                            + ' class="w-full border rounded" style="height:320px" title="'
                            + esc(a) + ' preview"></iframe></details>';
                    }
                    return '<p class="text-xs text-gray-500 mt-2">' + esc(a) + '</p>';
                }).join('')
                : '<p class="text-xs text-gray-500">no artifact for this run</p>')
            + '<div id="sb-disk-files" class="mt-4"></div>'
            + '</div>';
    }

    async function loadDiskFiles(host, x) {
        var box = host.querySelector('#sb-disk-files');
        if (!box || !x.workdir) return;
        var localWorkdir = String(x.workdir).replace(/\\/g, '/').replace(/^.*[\\/](results[\\/](?:sandbox|bakeoff)[\\/])/, '$1');
        try {
            var r = await fetch('/api/sandbox/workdir-files?workdir=' + encodeURIComponent(localWorkdir));
            if (!r.ok) { box.innerHTML = ''; return; }
            var j = await r.json();
            var files = j.files || [];
            if (!files.length) { box.innerHTML = ''; return; }
            var priority = ['model_output.txt', 'thinking.log', 'results.json'];
            var ordered = files.filter(function (p) {
                var name = p.split('/').pop();
                return priority.indexOf(name) !== -1 || /^results\/sandbox-/.test(name);
            });
            var rest = files.filter(function (p) { return ordered.indexOf(p) === -1; });
            var render = function (p) {
                var name = p.split('/').pop();
                var isHtml = /[.](html|htm)$/i.test(p);
                var label = priority.indexOf(name) !== -1 || /^results\/sandbox-/.test(name)
                    ? '<span class="badge badge-info">' + esc(name) + '</span>'
                    : '<span class="font-mono text-xs">' + esc(name) + '</span>';
                return '<li class="flex items-center justify-between gap-2 py-1 border-b border-gray-100">'
                    + label
                    + '<span class="flex gap-1">'
                    + (isHtml ? '<button type="button" class="btn btn-outline btn-sm sb-open-preview" data-url="'
                        + esc(fileUrl(p)) + '">Open preview</button>' : '')
                    + '<a class="btn btn-outline btn-sm" href="' + esc(fileUrl(p))
                    + '" target="_blank" rel="noopener">View</a></span></li>';
            };
            box.innerHTML = '<h4 class="font-bold mb-1">Files on disk for this run</h4>'
                + '<ul class="text-xs">' + ordered.concat(rest).map(render).join('') + '</ul>';
        } catch (e) { box.innerHTML = ''; }
    }

    function frontierReferencesHtml() {
        return '<div class="mt-4 border rounded p-3">'
            + '<h4 class="font-bold mb-1">Frontier references (read-only)</h4>'
            + '<p class="text-xs text-gray-500 mb-2">Reference outputs from other providers. '
            + 'They are not sandbox runs on this hardware.</p>'
            + '<ul class="text-xs">' + FRONTIER_REFS.map(function (f) {
                return '<li class="py-1 flex items-center justify-between gap-2 border-b border-gray-100">'
                    + '<span><span class="badge badge-warning">frontier reference</span> '
                    + '<span class="font-mono">' + esc(f.provider) + ' · ' + esc(f.task) + '</span></span>'
                    + '<a class="btn btn-outline btn-sm" href="' + esc(fileUrl(f.path))
                    + '" target="_blank" rel="noopener">Open</a></li>';
            }).join('') + '</ul></div>';
    }

    async function showCompareRuns(container, idA, idB) {
        container.innerHTML = '<p class="text-sm text-gray-500 p-3">Loading comparison...</p>';
        try {
            var responses = await Promise.all([
                fetch('/api/sandbox/run-id/' + encodeURIComponent(idA)),
                fetch('/api/sandbox/run-id/' + encodeURIComponent(idB)),
            ]);
            if (!responses[0].ok || !responses[1].ok) {
                throw new Error('HTTP ' + (responses[0].ok ? responses[1].status : responses[0].status));
            }
            var runs = await Promise.all(responses.map(function (r) { return r.json(); }));
            var html = '<div class="p-3 bg-gray-50 border-t">'
                + '<div class="flex items-center justify-between mb-2">'
                + '<h4 class="font-bold">Compare two runs</h4>'
                + '<button class="btn btn-outline btn-sm" id="sb-compare-back">Back</button>'
                + '</div><div class="grid md:grid-cols-2 gap-4">';
            runs.forEach(function (x) {
                var failing = [];
                (x.attempts || []).forEach(function (a) {
                    (a.failing_checks || []).forEach(function (f) { failing.push(f); });
                });
                failing = failing.filter(function (v, i, arr) { return arr.indexOf(v) === i; });
                var preview = (x.artifacts || []).map(function (a) {
                    var rel = x.workdir ? x.workdir.replace(/^results[\\/](sandbox|bakeoff)[\\/]/, '') + '/' + a : a;
                    var safeRel = rel.replace(/\\/g, '/');
                    if (/[.](html|htm)$/i.test(a)) {
                        return '<div class="mt-2 border rounded bg-black p-1">'
                            + '<iframe sandbox="allow-scripts" src="/api/sandbox/files?file_path=' + encodeURIComponent(safeRel) + '"'
                            + ' class="w-full border rounded" style="height:260px" title="' + esc(a) + ' preview"></iframe>'
                            + '</div>';
                    }
                    if (/[.](py|js|txt|json|md)$/i.test(a)) {
                        return '<details class="mt-2" open><summary class="text-sm font-semibold cursor-pointer">'
                            + esc(a) + '</summary>'
                            + '<iframe src="/api/sandbox/files?file_path=' + encodeURIComponent(safeRel) + '"'
                            + ' class="w-full border rounded" style="height:260px" title="' + esc(a) + ' preview"></iframe>'
                            + '</details>';
                    }
                    return '<p class="text-xs text-gray-500 mt-2">' + esc(a) + '</p>';
                }).join('');
                html += '<div class="border rounded p-3">'
                    + '<div class="font-mono text-xs text-gray-500 mb-1">' + esc(x.ts || '') + '</div>'
                    + '<div class="font-mono text-sm font-semibold mb-1">' + esc(x.model || '') + '</div>'
                    + '<div class="text-sm mb-2">' + esc(x.task || '') + ' ' + resultBadge(x) + '</div>'
                    + '<div class="text-xs text-gray-600 mb-2">score ' + scoreText(x) + ' · '
                    + (x.duration_s ? Number(x.duration_s).toFixed(0) + 's' : '-') + '</div>'
                    + (failing.length
                        ? '<ul class="text-xs text-red-600 mb-2">'
                            + failing.map(function (f) { return '<li>' + esc(f) + '</li>'; }).join('')
                            + '</ul>'
                        : '')
                    + (x.blend_file ? '<div class="text-xs font-mono text-gray-500 mb-2">.blend: '
                        + esc(x.blend_file) + '</div>' : '')
                    + preview
                    + '</div>';
            });
            html += '</div></div>';
            container.innerHTML = html;
            el('sb-compare-back').addEventListener('click', function () {
                renderExpansion();
            });
        } catch (e) {
            container.innerHTML = '<div class="p-3 bg-gray-50 border-t">'
                + '<p class="text-sm text-red-600">Failed to load comparison: '
                + esc((e && e.message) || e) + '</p>'
                + '<button class="btn btn-outline btn-sm mt-2" id="sb-compare-back">Back</button></div>';
            var back = el('sb-compare-back');
            if (back) back.addEventListener('click', function () { renderExpansion(); });
        }
    }

    async function loadTaskRuns() {
        var box = el('sb-runs');
        try {
            box.innerHTML = '<p class="text-sm text-gray-500">Loading history...</p>';
            var r = await fetch('/api/sandbox/runs?limit=1000');
            if (!r.ok) throw new Error('HTTP ' + r.status);
            var j = await r.json();
            historyRuns = j.runs || [];
            var ids = historyRuns.map(function (x) { return x.run_id; });
            if (pinnedRun != null && ids.indexOf(pinnedRun) === -1) pinnedRun = null;
            if (selectedRun != null && ids.indexOf(selectedRun) === -1) selectedRun = null;
            if (expandedModel) {
                var separator = expandedModel.indexOf('::');
                var origin = expandedModel.slice(0, separator);
                var model = expandedModel.slice(separator + 2);
                var stillListed = historyRuns.some(function (x) {
                    return originOf(x) === origin && x.model === model;
                });
                if (!stillListed) {
                    expandedModel = null;
                    openTask = null;
                }
            }
            renderHistory();
        } catch (e) {
            box.innerHTML = '<p class="text-sm text-red-600">Failed to load sandbox runs: '
                + esc((e && e.message) || e) + '</p>'
                + '<button class="btn btn-outline btn-sm mt-2" id="sb-runs-retry">Retry</button>';
            var retry = el('sb-runs-retry');
            if (retry) retry.addEventListener('click', loadTaskRuns);
        }
    }

    document.addEventListener('click', function (e) {
        var b = e.target && e.target.closest ? e.target.closest('.sb-open-preview') : null;
        if (b) window.open(b.dataset.url, '_blank', 'noopener');
    });

    var refreshRuns = el('sb-refresh-runs');
    if (refreshRuns) refreshRuns.addEventListener('click', loadTaskRuns);
    loadTaskRuns();
})();
