/*
 * Ratings and comparison of models, reasons of lost points, tokens, opening of
 * files and the choice of the look. The page leaves `data-rt-slot` elements;
 * this script fills them. Everything from the engine goes through esc().
 */
(() => {
  'use strict';
  const esc = (value) => String(value ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c]);
  const AREAS = {
    web: 'Web pages and games', writing: 'Writing', research: 'Research', thinking: 'Thinking and logic', security: 'Security',
    cad: '3D parts (CAD)', blender: 'Blender', vision: 'Pictures', custom: 'Own tests'
  };
  const whole = (value) => Number(value).toFixed(0);
  const speed = (value) => Number(value).toFixed(1) + ' tok/s';
  const clock = (value) => !(value > 0) ? '—' : value >= 90 ? `${Math.floor(value / 60)} min ${whole(value % 60)} s` : Number(value).toFixed(1) + ' s';
  // key: [name, how it is written, a lower number is better, has a best]
  const MEASURES = {
    score: ['Score', whole, false, true], first_score: ['First try', whole, false, true], passed: ['Passed', (v) => whole(v) + ' %', false, true],
    speed: ['Writing speed', speed, false, true], prompt_speed: ['Prompt reading speed', speed, false, true], time_s: ['Time for a test', clock, true, true],
    thinking: ['Thinking tokens', whole, true, false], output: ['Answer tokens', whole, true, false]
  };
  const show = (key, value) => value == null ? '—' : MEASURES[key][1](value);
  const state = { models: [], tasks: [], area: '', measure: 'score', sort: 'score', down: true, compared: [], comparedTasks: [] };
  const answers = new Map();
  const loading = new Set();
  let waiting = false;

  const modelName = (id) => {
    const model = (window.__REF_MODELS || []).find((m) => m.id === id);
    const name = (model && model.label) || (window.__REF_MODEL_NAMES || {})[id] || id;
    return String(name).split('/').pop().replace(/-GGUF$/, '');
  };
  const testName = (id) => ((window.__REF_SANDBOX_TASKS || []).find((t) => t.id === id) || {}).title || String(id).replace(/_/g, ' ');
  const area = (id) => AREAS[id] || AREAS.custom;
  // Two measures of text: the page translates whole text nodes, so each sentence stays in one.
  const panel = (title, hint, body) => `<section class="panel"><div class="panel-head"><div><h2>${esc(title)}</h2>${hint ? `<p>${esc(hint)}</p>` : ''}</div></div><div class="panel-body">${body}</div></section>`;
  const table = (head, body, kind = '') => `<div class="table-wrap" tabindex="0"><table class="${kind}"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`;
  const empty = (text) => `<div class="empty"><p>${esc(text)}</p></div>`;

  /** The answer for an address, or null while it is asked; the slots are drawn again when it comes. */
  function ask(path) {
    if (answers.has(path)) return answers.get(path);
    waiting = true;
    if (!loading.has(path)) {
      loading.add(path);
      fetch(path).then(async (res) => {
        const body = await res.json().catch(() => ({}));
        answers.set(path, res.ok ? body : { error: String(body.detail || 'HTTP ' + res.status) });
      }).catch((error) => answers.set(path, { error: String(error.message || error) })).finally(() => { loading.delete(path); drawAll(); });
    }
    return null;
  }
  const query = (path, models, tasks, areaId) => {
    const params = new URLSearchParams();
    models.forEach((id) => params.append('model', id));
    tasks.forEach((id) => params.append('task', id));
    if (areaId) params.append('area', areaId);
    return `${path}?${params}`;
  };

  function many(list, name, options) {
    const chosen = state[list];
    const text = chosen.length === 0 ? `${name}: all` : `${name}: ${chosen.length} chosen`;
    return `<details class="rt-many" data-rt-many="${list}"><summary class="btn btn-secondary btn-sm">${esc(text)}</summary><div>
      <button class="btn btn-ghost btn-sm" type="button" data-rt="clear" data-list="${list}">Show all</button>
      ${options.map(([id, label]) => `<label><input type="checkbox" data-rt-check="${list}" value="${esc(id)}" ${chosen.includes(id) ? 'checked' : ''}/><span>${esc(label)}</span></label>`).join('')}</div></details>`;
  }
  const testOptions = (items) => items.map((item) => [item.task, `${area(item.area)} · ${testName(item.task)}`]);

  function leader(models, key) {
    const most = Math.max(...models.map((m) => m.tests));
    const counted = models.filter((m) => m.tests * 2 >= most && m[key] > 0);
    return counted.sort((a, b) => MEASURES[key][2] ? a[key] - b[key] : b[key] - a[key])[0];
  }

  function map(models) {
    const points = models.filter((m) => m.speed > 0 && m.score != null);
    if (!points.length) return empty('Nothing measured in this selection yet.');
    const top = Math.max(...points.map((m) => m.speed));
    const power = 10 ** Math.floor(Math.log10(Math.max(top, 1)));
    const limit = [1, 2, 5, 10].map((step) => step * power).find((value) => value >= top);
    const x = (v) => 34 + (v / limit) * 500, y = (v) => 260 - (v / 100) * 245;
    const taken = points.map((m) => [x(m.speed) - 7, y(m.score) - 7, 14, 14]);
    const marks = points.map((m) => {
      const name = modelName(m.model), short = name.length > 22 ? name.slice(0, 21) + '…' : name, width = short.length * 6.6;
      const at = [x(m.speed), y(m.score)];
      const spot = [[10, -7], [-width - 10, -7], [-width / 2, 9], [-width / 2, -23]].map(([dx, dy]) => [at[0] + dx, at[1] + dy, width, 14])
        .find((box) => box[0] >= 30 && box[0] + width <= 548 && box[1] >= 0 && box[1] < 262 && !taken.some((t) => t[0] < box[0] + box[2] && t[0] + t[2] > box[0] && t[1] < box[1] + box[3] && t[1] + t[3] > box[1]));
      if (spot) taken.push(spot);
      return `<g tabindex="0"><title>${esc(name)}: ${whole(m.score)} / 100, ${speed(m.speed)}</title><circle cx="${at[0]}" cy="${at[1]}" r="6" fill="var(--accent)" stroke="var(--surface)" stroke-width="2"/>${spot ? `<text class="rt-name" translate="no" x="${spot[0]}" y="${spot[1] + 11}">${esc(short)}</text>` : ''}</g>`;
    }).join('');
    const grid = [0, 50, 100].map((v) => `<line x1="34" x2="534" y1="${y(v)}" y2="${y(v)}" stroke="var(--border)"/><text x="27" y="${y(v) + 4}" text-anchor="end">${v}</text>`).join('');
    return `<svg viewBox="0 0 550 284" role="group" aria-label="Speed and score">${grid}<text x="34" y="279">0</text><text x="534" y="279" text-anchor="end">${limit} tok/s</text>${marks}</svg>`;
  }

  function ratings() {
    const answer = ask(query('/api/ratings', state.models, state.tasks, state.area));
    if (!answer) return empty('Loading…');
    if (answer.error) return empty(answer.error);
    if (!answer.all_models.length) return empty('No test has been measured yet. Start one with New run.');
    const models = answer.models;
    const areas = Object.keys(AREAS).filter((id) => answer.all_tasks.some((t) => t.area === id));
    const options = answer.all_models.map((id) => [id, modelName(id)]).sort((a, b) => a[1].localeCompare(b[1]));
    const any = state.models.length || state.tasks.length || state.area;
    const filters = `<div class="rt-filters">${many('models', 'Models', options)}
      <select class="field-select" data-rt-select="area" aria-label="Area"><option value="">All areas</option>${areas.map((id) => `<option value="${id}" ${state.area === id ? 'selected' : ''}>${esc(area(id))}</option>`).join('')}</select>
      ${many('tasks', 'Tests', testOptions(answer.all_tasks))}${any ? '<button class="btn btn-ghost btn-sm" type="button" data-rt="clear-all">Clear filters</button>' : ''}</div>`;
    if (!models.length) return `<div class="rt">${filters}${empty('No result fits these filters.')}</div>`;
    const cards = [['score', 'Best score'], ['speed', 'Fastest writing'], ['prompt_speed', 'Fastest reading'], ['time_s', 'Shortest time']].map(([key, title]) => {
      const best = leader(models, key);
      return `<article class="panel kpi"><span class="kpi-label">${title}</span><strong class="kpi-value kpi-value--sm">${best ? show(key, best[key]) : '—'}</strong><span class="kpi-sub" translate="no">${best ? esc(modelName(best.model)) : ''}</span></article>`;
    }).join('');
    const [name, , low] = MEASURES[state.measure];
    const bars = models.filter((m) => m[state.measure] != null).sort((a, b) => low ? a[state.measure] - b[state.measure] : b[state.measure] - a[state.measure]);
    const max = ['score', 'first_score', 'passed'].includes(state.measure) ? 100 : Math.max(...bars.map((m) => m[state.measure]), 1);
    const chart = `<select class="field-select" data-rt-select="measure" aria-label="What to show">${Object.entries(MEASURES).map(([key, m]) => `<option value="${key}" ${state.measure === key ? 'selected' : ''}>${m[0]}</option>`).join('')}</select>
      <div class="mt-3">${bars.map((m) => `<button class="rt-bar" type="button" data-rt="open-model" data-model="${esc(m.model)}" title="${esc(`${modelName(m.model)}: ${name} ${show(state.measure, m[state.measure])}, ${m.tests} tests`)}"><span translate="no">${esc(modelName(m.model))}</span><span><i style="width:${Math.min(100, 100 * m[state.measure] / max)}%"></i></span><span>${show(state.measure, m[state.measure])}</span></button>`).join('')}</div>`;
    const heat = table(`<th>Model</th>${areas.map((id) => `<th>${esc(area(id))}</th>`).join('')}`, models.map((m) => `<tr><td translate="no">${esc(modelName(m.model))}</td>${areas.map((id) => {
      const found = m.areas.find((item) => item.area === id);
      return found ? `<td style="background:color-mix(in oklab, var(--accent) ${Math.round(found.score * 0.34)}%, var(--surface))" title="${esc(`${modelName(m.model)}, ${area(id)}: score ${whole(found.score)}, ${found.tests} tests`)}">${whole(found.score)}</td>` : '<td>—</td>';
    }).join('')}</tr>`).join(''), 'rt-heat');
    const value = (m) => state.sort === 'model' ? modelName(m.model).toLowerCase() : m[state.sort];
    const rows = models.slice().sort((a, b) => {
      const [x, y] = [value(a), value(b)];
      if (x == null || y == null) return (x == null) - (y == null);
      const order = x < y ? -1 : x > y ? 1 : 0;
      return state.down ? -order : order;
    });
    const heading = (key, text) => `<th aria-sort="${state.sort === key ? (state.down ? 'descending' : 'ascending') : 'none'}"><button type="button" data-rt="sort" data-key="${key}"><span>${text}</span>${state.sort === key ? ` <span aria-hidden="true">${state.down ? '▼' : '▲'}</span>` : ''}</button></th>`;
    const numbers = table(`${heading('model', 'Model')}${Object.entries(MEASURES).map(([key, m]) => heading(key, m[0])).join('')}<th>Tests</th>`, rows.map((m) => `<tr><td><button type="button" translate="no" data-rt="open-model" data-model="${esc(m.model)}">${esc(modelName(m.model))}</button></td>${Object.keys(MEASURES).map((key) => `<td class="cell-num">${key === 'thinking' && m.estimated ? '≈ ' : ''}${show(key, m[key])}</td>`).join('')}<td class="cell-num">${m.tests}</td></tr>`).join(''));
    const list = (items) => items.map((item) => `<span>${esc(area(item.area))}</span> (${whole(item.score)})`).join(', ');
    const words = models.map((m) => `<section class="panel"><div class="panel-head"><div><h2 translate="no">${esc(modelName(m.model))}</h2><p>${m.tests} tests, ${m.runs} runs</p></div></div><div class="panel-body"><dl class="about-list">
      <dt>Strong</dt><dd>${list(m.strong) || 'nothing above 85 points yet'}</dd><dt>Falls behind</dt><dd>${list(m.weak) || 'nothing below 60 points'}</dd>
      ${m.untested.length ? `<dt>Not tested</dt><dd>${m.untested.map((id) => `<span>${esc(area(id))}</span>`).join(', ')}</dd>` : ''}</dl></div></section>`).join('');
    return `<div class="rt">${filters}<section class="kpi-grid">${cards}</section>
      <div class="rt-pair">${panel('Models side by side', 'Click a model to see its runs.', chart)}${panel('Speed and score', 'Up is better, right is faster.', map(models))}</div>
      ${panel('Where each model is good', 'Average score in each area. A stronger colour is a higher score, a dash was not tested.', heat)}
      ${panel('All numbers', 'Click a heading to sort. Times and tokens are averages for one test, retakes included.', numbers)}
      <div class="rt-pair">${words}</div></div>`;
  }

  function fact(f) {
    const model = modelName(f.model || ''), than = modelName(f.than || '');
    return {
      better: () => `${model} has an average score ${whole(f.points)} points higher than ${than}.`,
      close: () => `The average scores differ by only ${Number(f.points).toFixed(1)} points, which can be chance.`,
      quicker: () => `${model} finishes a test ${Number(f.times).toFixed(1)} times faster than ${than}.`,
      area: () => `${area(f.area)}: ${model} leads by ${whole(f.points)} points.`,
      thinks_more: () => `${model} thinks a lot: about ${whole(f.tokens)} tokens for a test.`,
      few_tests: () => `Number of common tests: ${f.count}. Take this as a hint, not as a proof.`,
      mixed_rules: () => `Tests scored by different rules: ${f.count}. Repeat them with both models for a fair result.`
    }[f.kind]?.();
  }

  function compare() {
    const base = ask('/api/ratings?');
    if (!base) return empty('Loading…');
    if (base.error) return empty(base.error);
    if (base.all_models.length < 2) return empty('Two models with at least one measured test are needed.');
    state.compared = state.compared.filter((id) => base.all_models.includes(id));
    const chips = base.all_models.map((id) => [id, modelName(id)]).sort((a, b) => a[1].localeCompare(b[1]))
      .map(([id, label]) => `<button class="btn btn-secondary btn-sm" type="button" translate="no" data-rt="pick" data-model="${esc(id)}" aria-pressed="${state.compared.includes(id)}" title="${esc(id)}">${esc(label)}</button>`).join('');
    const first = panel('1. Models', 'Choose two or more', `<div class="rt-chips">${chips}</div>`);
    if (state.compared.length < 2) return `<div class="rt">${first}${empty('Choose at least two models above.')}</div>`;
    const answer = ask(query('/api/ratings/compare', state.compared, state.comparedTasks, ''));
    if (!answer) return `<div class="rt">${first}${empty('Loading…')}</div>`;
    if (answer.error) return `<div class="rt">${first}${empty(answer.error)}</div>`;
    const missing = state.compared.filter((id) => (answer.missing[id] || []).length).map((id) => `<p class="snapshot-note">${esc(`${modelName(id)} did not do: ${answer.missing[id].map(testName).join(', ')}`)}</p>`).join('');
    const second = panel('2. Tests', `${answer.available.length} tests were done by all chosen models`, (answer.available.length
      ? many('comparedTasks', 'Tests', testOptions(answer.available))
      : `<p>These models have no test in common yet. Run the same test with each of them.</p>`) + missing);
    if (!answer.tests.length) return `<div class="rt">${first}${second}</div>`;
    const v = answer.verdict, keep = modelName(v.keep || '');
    const title = v.reason === 'score' ? `Keep ${keep}: it does these tests better.` : v.reason === 'time' ? `Keep ${keep}: the results are as good and it needs less time.`
      : 'The numbers do not decide: the models are equally good here. Compare how their results look, or run more tests.';
    const verdict = panel('Which one to keep', '', `<p class="rt-keep">${esc(title)}</p><ul class="rt-facts">${v.facts.map(fact).filter(Boolean).map((text) => `<li>${esc(text)}</li>`).join('')}</ul>
      <p class="snapshot-note">The score says whether a result works, not whether it is beautiful. Choose one test above to see the results next to each other.</p>`);
    const head = (text) => `<th>${text}</th>${state.compared.map((id) => `<th translate="no">${esc(modelName(id))}</th>`).join('')}`;
    const line = (label, values, low, hasBest, write) => {
      const known = values.filter((x) => x != null), best = low ? Math.min(...known) : Math.max(...known);
      const alone = hasBest && known.filter((x) => x === best).length === 1;
      return `<tr><td>${label}</td>${values.map((x) => `<td class="cell-num ${alone && x === best ? 'rt-best' : ''}">${write(x)}</td>`).join('')}</tr>`;
    };
    const totals = Object.entries(MEASURES).map(([key, [label, , low, best]]) => line(label, answer.totals.map((m) => m[key]), low, best, (x) => show(key, x))).join('')
      + line('Tests won', answer.totals.map((m) => m.wins), false, true, (x) => x ?? '—');
    const tests = answer.tests.map((t) => `<tr><td>${esc(testName(t.task))}</td>${t.results.map((c) => `<td class="cell-num ${t.winner === c.model ? 'rt-best' : ''}"><button type="button" title="Open this result" data-action="open-detail" data-id="${esc(c.run_id)}">${whole(c.score)} · ${clock(c.time_s)}</button></td>`).join('')}</tr>`).join('');
    const beside = answer.tests.length === 1 ? `<div class="rt-pair">${answer.tests[0].results.map((c) => `<section class="panel"><div class="panel-head"><div><h2 translate="no">${esc(modelName(c.model))}</h2><p>Score ${whole(c.score)} in ${clock(c.time_s)}</p></div><button class="btn btn-secondary btn-sm" type="button" data-action="open-detail" data-id="${esc(c.run_id)}">Open this result</button></div><div class="panel-body">${preview(c.run_id)}</div></section>`).join('')}</div>` : '';
    return `<div class="rt">${first}${second}${verdict}
      ${panel('Side by side', `Averages of ${answer.tests.length} common tests. The best number in a row is coloured and bold.`, table(head('Average'), totals))}
      ${panel('Test by test', 'Score and time of each model. Click a score to open that result.', table(head('Test'), tests))}${beside}</div>`;
  }

  const detailOf = (id) => ask(`/api/sandbox/run-detail/${encodeURIComponent(id)}`);
  function preview(id) {
    const detail = detailOf(id);
    if (!detail) return empty('Loading…');
    if (detail.error) return empty(detail.error);
    const file = (detail.files || []).find((f) => ['page', 'model', 'image'].includes(f.kind));
    if (file) return `<img class="rt-shot" alt="${esc(file.name)}" src="/api/sandbox/${file.kind === 'image' ? 'image' : 'preview'}?file_path=${encodeURIComponent(file.path)}"/><div class="page-actions mt-3">${fileButtons(file)}</div>`;
    const text = (detail.output || []).filter((item) => !item.done).pop();
    return text ? `<pre class="code-block">${esc(String(text.text).slice(0, 1500))}</pre>` : empty('The model returned nothing in this run.');
  }

  const fileButtons = (file) => `${file.opens === 'app' ? `<button class="btn btn-secondary btn-sm" type="button" data-rt="open" data-what="file" data-path="${esc(file.path)}" title="Opens in the program you use for this type of file">Open in its program</button>` : ''}<button class="btn btn-ghost btn-sm" type="button" data-rt="open" data-what="folder" data-path="${esc(file.path)}" title="Shows the file in its folder, ready to be copied or sent">Open folder</button>`;

  function files(slot) {
    const detail = detailOf(slot.dataset.run);
    if (!detail || detail.error || !(detail.files || []).length) return '';
    return table('<th>File</th><th></th>', detail.files.map((f) => `<tr><td translate="no">${esc(f.name)}</td><td><span class="page-actions">${fileButtons(f)}</span></td></tr>`).join(''));
  }

  function checks(slot) {
    const detail = detailOf(slot.dataset.run);
    if (!detail) return empty('Loading…');
    if (detail.error) return empty(detail.error);
    if (!(detail.checks || []).length) return empty('Nothing was checked in this run.');
    return detail.checks.map((c) => `<div class="rt-check"><div><b class="${c.passed ? 'ok' : 'bad'}" aria-hidden="true">${c.passed ? '✓' : '✗'}</b> <span translate="no">${esc(c.name.replace(/_/g, ' '))}</span> ${c.passed ? '' : `<b class="bad">${c.critical ? 'failed, required' : 'failed'}</b>${c.points > 0 ? ` <b class="bad">−${whole(c.points)} points</b>` : ''}`}</div>
      ${c.passed ? '' : (c.reasons.length ? c.reasons.map((r) => { let next = 0; return `<p>${esc(r.text.replace(/\{\}/g, () => r.args[next++] ?? ''))}</p>`; }).join('') : '<p>This older run did not keep the reason. Run the test again to see it.</p>')}</div>`).join('');
  }

  function usage(slot) {
    const detail = detailOf(slot.dataset.run), u = detail && detail.usage;
    if (!u) return '';
    const about = u.estimated ? '≈ ' : '';
    const reading = Number(slot.dataset.reading) || 0;
    const row = (name, tokens, took, rate, sign = '') => `<tr><td>${name}</td><td class="cell-num">${tokens == null ? '—' : sign + whole(tokens)}</td><td class="cell-num">${clock(took)}</td><td class="cell-num">${rate > 0 ? speed(rate) : '—'}</td></tr>`;
    const time = (u.input_s || 0) + (u.thinking_s || 0) + (u.output_s || 0);
    return `<h3>Tokens and time</h3>${table('<th>Part</th><th>Tokens</th><th>Time</th><th>Speed</th>',
      row('Reading the prompt (input)', u.input, u.input_s, reading) + row('Thinking', u.thinking, u.thinking_s, u.thinking / u.thinking_s, about)
      + row('Writing the answer (output)', u.output, u.output_s, u.output / u.output_s, about) + row('Model together', u.output == null ? null : (u.input || 0) + (u.thinking || 0) + u.output, time, 0)
      + `<tr><td>Whole test, with loading, checks and retakes</td><td></td><td class="cell-num">${clock(Number(slot.dataset.total) / 1000)}</td><td></td></tr>`)}
      ${u.estimated ? '<p class="snapshot-note">The model program reported one number for thinking and answer together. They are divided here by the length of both texts.</p>' : ''}`;
  }

  function look() {
    const now = window.Look.get();
    const group = (name, title, options) => `<div class="field"><span>${title}</span><div class="rt-chips">${options.map(([value, label, sample]) => `<button class="btn btn-secondary btn-sm rt-swatch" type="button" data-rt="look" data-name="${name}" data-value="${value}" aria-pressed="${now[name] === value}">${sample ? `<i style="--sample:${sample}"></i>` : ''}<span>${label}</span></button>`).join('')}</div></div>`;
    return `<section class="panel"><div class="panel-head"><div><h2>Look</h2><p>Changes at once and is remembered</p></div><button class="btn btn-ghost btn-sm" type="button" data-rt="look-reset">Back to the original look</button></div><div class="panel-body" style="display:grid;gap:14px">
      ${group('colours', 'Colours', [['paper', 'Paper', '#2452e0'], ['ocean', 'Ocean', '#0b6285'], ['forest', 'Forest', '#2c6e3f'], ['violet', 'Violet', '#6a3fc7'], ['sunset', 'Sunset', '#a23d0d'], ['contrast', 'High contrast', '#0033cc']])}
      ${group('elements', 'Size of buttons, rows and spaces', [['small', 'Compact'], ['normal', 'Normal'], ['large', 'Large']])}
      ${group('corners', 'Corners', [['small', 'Sharp'], ['normal', 'Normal'], ['large', 'Round']])}
      ${group('menu', 'Width of the menu', [['small', 'Narrow'], ['normal', 'Normal'], ['large', 'Wide']])}
      ${group('blocks', 'Height of blocks', [['equal', 'All equal'], ['content', 'By content']])}</div></section>`;
  }

  // ------------------------------------------------ models page and deleting

  const isGone = (id) => ((answers.get('/api/results/models') || {}).models || []).some((m) => m.model === id && !m.installed);
  function models() {
    const view = window.Look.get().models;
    const options = [['list', 'List'], ['1', '1 in a row'], ['2', '2 in a row'], ['3', '3 in a row'], ['4', '4 in a row']];
    return `<div class="rt-filters"><input class="field-input" type="search" data-rt-search placeholder="Search models…" aria-label="Search models…" value="${esc(state.search || '')}"/>
      <select class="field-select" data-rt-view aria-label="View">${options.map(([value, label]) => `<option value="${value}" ${view === value ? 'selected' : ''}>${label}</option>`).join('')}</select>
      <button class="btn btn-secondary btn-sm" type="button" data-rt="delete" data-model="gone">Delete results…</button></div><p class="snapshot-note" data-rt-none hidden>No model fits this search.</p>`;
  }
  /** Ask once per visit of the page which models are still here, and mark the others. */
  async function markGone() {
    const path = '/api/results/models';
    if (!answers.has(path)) {
      try { const res = await fetch(path); if (res.ok) answers.set(path, await res.json()); } catch (_) { /* the cards stay as they are */ }
    }
    document.querySelectorAll('.model-cards .model-card').forEach((card) => {
      const pill = card.querySelector('.pill-neutral');
      if (pill && isGone(card.querySelector('[data-model]').dataset.model)) { pill.className = 'pill pill-warn'; pill.innerHTML = '<span class="dot"></span>not on this computer'; }
    });
  }
  /** Hide the cards that do not fit the search; the page itself draws them. */
  function search() {
    const wanted = (state.search || '').trim().toLowerCase();
    const cards = [...document.querySelectorAll('.model-cards .model-card')];
    cards.forEach((card) => { card.hidden = !!wanted && !card.textContent.toLowerCase().includes(wanted) && !card.querySelector('[data-model]').dataset.model.toLowerCase().includes(wanted); });
    document.querySelectorAll('[data-rt-none]').forEach((note) => { note.hidden = !cards.length || cards.some((card) => !card.hidden); });
  }

  const cleanup = { ids: null, model: 'all', status: 'all', kept: [], busy: false };
  let dialog = null;
  function chosen() {
    return (window.__REF_RUNS || []).filter((run) => {
      if (run.status === 'running') return false;
      if (cleanup.ids) return cleanup.ids.includes(run.id);
      const model = cleanup.model === 'all' || (cleanup.model === 'gone' ? isGone(run.modelId) && !cleanup.kept.includes(run.modelId) : run.modelId === cleanup.model);
      return model && (cleanup.status === 'all' || run.status === cleanup.status);
    });
  }
  function drawDialog() {
    if (!dialog || !dialog.open) return;
    const runs = window.__REF_RUNS || [];
    let choice = '';
    if (!cleanup.ids) {
      const names = [...new Set(runs.map((run) => run.modelId))].filter(Boolean).map((id) => [id, modelName(id)]).sort((a, b) => a[1].localeCompare(b[1]));
      const option = (now) => ([value, label]) => `<option value="${esc(value)}" ${now === value ? 'selected' : ''}>${esc(label)}</option>`;
      choice = `<label class="field"><span>Model</span><select class="field-select" data-rt-clean="model">${[['all', 'All models'], ['gone', 'Models no longer on this computer'], ...names].map(option(cleanup.model)).join('')}</select></label>
        <label class="field"><span>Status</span><select class="field-select" data-rt-clean="status">${[['all', 'All results'], ['success', 'Passed'], ['failed', 'Failed'], ['not_measured', 'Not measured']].map(option(cleanup.status)).join('')}</select></label>`;
      if (cleanup.model === 'gone') {
        const answer = ask('/api/results/models');
        if (!answer) choice += '<p>Looking for the models on this computer…</p>';
        else if (answer.error) choice += `<p>${esc(answer.error)}</p>`;
        else {
          const gone = answer.models.filter((m) => !m.installed);
          choice += gone.length ? `<div class="rt-gone">${gone.map((m) => `<label><input type="checkbox" data-rt-kept value="${esc(m.model)}" ${cleanup.kept.includes(m.model) ? '' : 'checked'}/><span translate="no" title="${esc(m.model)}">${esc(modelName(m.model))}</span></label>`).join('')}</div>` : '<p>All models with results are still on this computer.</p>';
          if (answer.silent.length) choice += `<p class="snapshot-note">${esc(`These programs are not running, so their models may be missing here: ${answer.silent.join(', ')}. Untick a model you still have.`)}</p>`;
        }
      }
    }
    const list = chosen();
    const counts = new Map();
    list.forEach((run) => counts.set(run.modelId, (counts.get(run.modelId) || 0) + 1));
    const scroll = dialog.querySelector('.rt-gone')?.scrollTop || 0;
    dialog.innerHTML = `<div class="modal-head"><h2 id="rt-clean-title">Delete results</h2></div><div class="modal-body rt-clean">${choice}
      <strong>${`Results to delete: ${list.length}`}</strong><ul>${[...counts].map(([id, count]) => `<li translate="no">${esc(modelName(id))}: ${count}</li>`).join('')}</ul>
      <p class="rt-warning">Their files are deleted too. This cannot be undone.</p></div>
      <div class="modal-foot"><button class="btn btn-secondary" type="button" data-rt-clean-cancel>Cancel</button><button class="btn btn-danger" type="button" data-rt-clean-go ${list.length && !cleanup.busy ? '' : 'disabled'}>${cleanup.busy ? 'Deleting…' : `Delete: ${list.length}`}</button></div>`;
    const gone = dialog.querySelector('.rt-gone');
    if (gone) gone.scrollTop = scroll;
  }
  function openDelete(model = 'all', status = 'all', ids = null) {
    if (!dialog) {
      dialog = document.createElement('dialog');
      dialog.className = 'modal modal-sm';
      dialog.setAttribute('aria-labelledby', 'rt-clean-title');
      document.body.appendChild(dialog);
      dialog.addEventListener('click', (event) => {
        if (event.target.closest('[data-rt-clean-cancel]')) dialog.close();
        if (event.target.closest('[data-rt-clean-go]')) remove();
      });
    }
    // The disk is looked at again each time: models come and go.
    answers.delete('/api/results/models');
    Object.assign(cleanup, { ids, model, status, kept: [], busy: false });
    dialog.showModal();
    drawDialog();
  }
  async function remove() {
    const list = chosen();
    cleanup.busy = true;
    drawDialog();
    try {
      const body = { tests: list.filter((run) => run.sandbox).map((run) => run.id), searches: list.filter((run) => !run.sandbox).map((run) => run.id) };
      const res = await fetch('/api/results/delete', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
      const answer = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(String(answer.detail || 'HTTP ' + res.status));
      dialog.close();
      document.dispatchEvent(new CustomEvent('ratings:deleted'));
      toast(`Deleted results: ${answer.deleted}`, false);
      window.Ratings.outdated();
      await window.__REF_RELOAD();
    } catch (error) { toast(String(error.message || error)); cleanup.busy = false; drawDialog(); }
  }

  const SLOTS = { ratings, compare, checks, usage, files, look, models };
  function draw(slot) {
    const open = [...slot.querySelectorAll('details[open][data-rt-many]')].map((d) => [d.dataset.rtMany, d.querySelector('div').scrollTop]);
    const focus = slot.contains(document.activeElement) ? document.activeElement : null;
    const same = focus && Object.entries(focus.dataset).map(([k, v]) => `[data-${k.replace(/[A-Z]/g, (c) => '-' + c.toLowerCase())}="${CSS.escape(v)}"]`).join('');
    const value = focus && focus.type === 'checkbox' ? `[value="${CSS.escape(focus.value)}"]` : '';
    waiting = false;
    const html = SLOTS[slot.dataset.rtSlot](slot);
    // Keep what is shown until the answer comes, so an open list stays open.
    slot.setAttribute('aria-busy', String(waiting));
    if (waiting && slot.childElementCount) return;
    slot.innerHTML = html;
    for (const [name, top] of open) {
      const list = slot.querySelector(`details[data-rt-many="${name}"]`);
      if (list) { list.open = true; list.querySelector('div').scrollTop = top; }
    }
    if (same) slot.querySelector(same + value)?.focus({ preventScroll: true });
  }
  function drawAll() { document.querySelectorAll('[data-rt-slot]').forEach(draw); drawDialog(); }

  function toast(text, bad = true) {
    const host = document.getElementById('toast-stack') || document.body;
    const note = document.createElement('div');
    note.className = bad ? 'toast is-error' : 'toast'; note.setAttribute('role', 'alert'); note.textContent = text;
    host.appendChild(note); setTimeout(() => note.remove(), 6000);
  }
  async function openFile(path, what) {
    try {
      const res = await fetch('/api/sandbox/open', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ file_path: path, what }) });
      if (!res.ok) toast(String((await res.json().catch(() => ({}))).detail || 'HTTP ' + res.status));
    } catch (error) { toast(String(error.message || error)); }
  }

  document.addEventListener('click', (event) => {
    document.querySelectorAll('details.rt-many[open]').forEach((d) => { if (!d.contains(event.target)) d.open = false; });
    const el = event.target.closest('[data-rt]');
    if (!el) return;
    const data = el.dataset;
    if (data.rt === 'delete') { openDelete(data.model, data.status); return; }
    if (data.rt === 'open') { openFile(data.path, data.what); return; }
    if (data.rt === 'look') window.Look.set(data.name, data.value);
    if (data.rt === 'look-reset') window.Look.reset();
    if (data.rt === 'clear') state[data.list] = [];
    if (data.rt === 'clear-all') Object.assign(state, { models: [], tasks: [], area: '' });
    if (data.rt === 'sort') {
      const again = state.sort === data.key;
      state.down = again ? !state.down : data.key !== 'model' && !MEASURES[data.key][2];
      state.sort = data.key;
    }
    if (data.rt === 'pick') {
      state.compared = state.compared.includes(data.model) ? state.compared.filter((id) => id !== data.model) : [...state.compared, data.model].slice(-12);
      state.comparedTasks = [];
    }
    if (data.rt === 'open-model') { document.dispatchEvent(new CustomEvent('ratings:model', { detail: data.model })); return; }
    drawAll();
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const list = document.querySelector('details.rt-many[open]');
    if (list) { list.open = false; list.querySelector('summary').focus(); }
  });
  document.addEventListener('input', (event) => {
    if (!event.target.matches('[data-rt-search]')) return;
    state.search = event.target.value;
    search();
  });
  document.addEventListener('change', (event) => {
    const el = event.target;
    if (el.matches('[data-rt-view]')) { window.Look.set('models', el.value); return; }
    if (el.dataset.rtClean) { cleanup[el.dataset.rtClean] = el.value; drawDialog(); dialog.querySelector(`[data-rt-clean="${el.dataset.rtClean}"]`).focus(); return; }
    if (el.matches('[data-rt-kept]')) { cleanup.kept = el.checked ? cleanup.kept.filter((id) => id !== el.value) : [...cleanup.kept, el.value]; drawDialog(); return; }
    if (el.dataset.rtCheck) {
      const list = el.dataset.rtCheck;
      state[list] = el.checked ? [...state[list], el.value] : state[list].filter((id) => id !== el.value);
    } else if (el.dataset.rtSelect) state[el.dataset.rtSelect] = el.value;
    else return;
    drawAll();
  });
  new MutationObserver((changes) => {
    for (const change of changes) for (const node of change.addedNodes) {
      if (node.nodeType !== 1) continue;
      if (node.dataset.rtSlot) draw(node);
      node.querySelectorAll('[data-rt-slot]').forEach(draw);
      if (node.querySelector('.model-cards')) { search(); markGone(); }
    }
  }).observe(document.body, { childList: true, subtree: true });

  /** New runs arrived. */
  window.Ratings = { remove: openDelete, outdated() { answers.clear(); drawAll(); } };
  drawAll();
})();
