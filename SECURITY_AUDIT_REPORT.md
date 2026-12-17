# Security Audit Report - LM Studio Optimiser

- **Date:** 2026-12-15
- **Workspace:** `D:\AI\Projekty\LM_Studio_Optimiser`
- **Revision audited:** `main` @ `0c15d07` (in sync with `origin/main`) plus pre-existing uncommitted changes (`docs/UNSLOTH_DESKTOP.md`, `pyproject.toml`, `tests/test_unsloth_live.py`) which were preserved.
- **Auditor:** automated agent (SubQ Savant) acting as application security engineer.

## A. Executive summary

LM Studio Optimiser is a local-first developer tool: a FastAPI + Jinja2 web UI, a Typer CLI, a SQLite store and a set of host clients that talk to LM Studio, Ollama, llama.cpp, Unsloth and Blender. It is designed to run on `127.0.0.1` without authentication, which is the dominant factor for every severity call below.

Overall the codebase showed **unusually good security hygiene** for a local tool: every file-serving endpoint has a `resolve()` + `relative_to()` traversal guard, sandbox HTML artifacts are served in an opaque origin (`CSP sandbox allow-scripts`, `nosniff`), model-rendered pages in headless Chrome get `--host-resolver-rules=MAP * ~NOTFOUND` (only pinned CDN hosts reachable), the WebSocket enforces the API token for non-loopback clients, the web server refuses to bind non-loopback without an explicit opt-in, and the CI workflow uses least-privilege permissions. No secrets exist in tracked files or in 523 commits of history.

The remaining risk concentrates in **execution of untrusted model output** (in-process `exec` during scoring, the sandbox runner's shell), the **unsigned self-updater**, and **dependency advisories** (orjson has four published advisories with no fixed release). The deepest issues were in the local API surface: an unvalidated id reached a recursive delete, an Ollama-defaults path resolver allowed traversal, and one artifact endpoint served model-written HTML same-origin without the sandbox CSP - all three are fixed and covered by regression tests. Architectural issues are documented with a proposed plan instead of an uncontrolled rewrite.

## B. Scan coverage

| Tool | Version | Mode | Scope |
|---|---|---|---|
| Gitleaks | 8.30.1 | `git` (history) and `dir` (working tree) | whole repo, 523 commits |
| Semgrep | 1.189.0 | `p/python`, `p/javascript`, `p/secrets` | 364 tracked files (excl. tests/benchmarks per run config) |
| Trivy | 0.77.0 | `fs` - vuln, secret, misconfig | repo root, local-data dirs excluded |
| OSV-Scanner | 2.7.1 | `scan source --lockfile uv.lock` | 59 resolved packages |
| pip-audit | 2.10.1 | `--path .venv/Lib/site-packages` | installed dev+runtime env |
| pytest | 9.2.0 | full suite | both test roots |

**Not run / not available:** Nuclei (no maintained template set installed; no long-running local deployment during the audit), Shannon and Strix (active pentest tools - require explicit approval and an isolated deployment; Docker is not installed on this machine), Docker/container scans (no Dockerfile, compose, Kubernetes or Terraform in the repo), Gitleaks via Trivy (covered by Gitleaks itself).

**Environment note:** the local virtualenv runs CPython 3.13.18 (rebuilt with `uv`), while CI targets 3.12 and the project requires >= 3.11.

## C. Findings summary

| Severity | Initial | Fixed | Remaining |
|---|---:|---:|---:|
| Critical | 0 | 0 | 0 |
| High | 1 | 1 | 0 |
| Medium | 5 | 3 | 2 |
| Low | 7 | 4 | 3 |
| Informational | 3 | 0 | 3 |

Counts reflect verified findings after deduplication and false-positive removal, not raw scanner hits.

## D. Detailed findings

### F-01 - filelock 4.2.7 carries 30 published advisories (Low, dev-only) - FIXED
- **Files:** `uv.lock` (transitive dev dependency of pre-commit/virtualenv).
- **Root cause:** outdated lock entry; filelock fixed the lock-race family in 4.3.0+.
- **Evidence:** pip-audit and OSV both flagged it (GHSA/CVE-2026-1443xx); several rated Medium by the scanners, but it is not part of the shipped runtime.
- **Remediation:** targeted `uv lock --upgrade-package filelock` -> 4.6.1, `uv sync`.
- **Verification:** pip-audit re-run shows filelock clean.

### F-02 - Allowlisted executable could be chained with shell operators (Low) - FIXED
- **Files:** `lm_optimizer/services/sandbox_lab.py` (`SandboxPolicy.is_command_allowed`), used by `lm_optimizer/services/sandbox_runner.py` (`shell=True`).
- **Root cause:** the allowlist only inspected the first token, while the command was executed through a shell: `python x.py & powershell ...` passed the check.
- **Evidence:** Semgrep `subprocess-shell-true`; code review. The command itself is currently built from repo-controlled task definitions, so this was not attacker-controlled today - fixed as defense in depth.
- **Remediation:** quote-aware shell-metacharacter guard (`_has_shell_metacharacters`) before the executable check; operators count only outside quotes, expansion characters (`$`, backtick, `%`, `!`) are always rejected.
- **Verification:** new regression test `test_policy_blocks_shell_chaining_behind_an_allowed_executable` (8 payloads); `tests/test_sandbox_lab.py` passes.

### F-03 - `shell=True` with interpolated paths in `tools/compare_models.py` (Low) - FIXED
- **Files:** `tools/compare_models.py` (`screenshot` fallback).
- **Root cause:** artifact/output paths were interpolated into a shell string.
- **Evidence:** Semgrep `subprocess-shell-true`; paths can originate from model-written artifact names.
- **Remediation:** argv list, no shell.
- **Verification:** new regression test asserts a list argv is used and `shell` is never passed.

### F-04 - Model-generated `.blend` opened without `--disable-autoexec` (Low) - FIXED
- **Files:** `lm_optimizer/services/blend_inspect.py`, `lm_optimizer/services/blender_render.py`.
- **Root cause:** Blender was launched with `--factory-startup` (which keeps autoexec off by default) but without the explicit flag - a defense-in-depth gap if defaults ever change or a user profile leaks in.
- **Remediation:** added `--disable-autoexec` to both invocations.
- **Verification:** regression tests assert the flag is present in the constructed argv.

### F-05 - orjson 3.13.0: four advisories, no fixed release (Medium) - REMAINING
- **Files:** `pyproject.toml` (`orjson>=3.9.0`), used by `lm_optimizer/storage/run_checkpoint.py`, `lm_optimizer/api/routes.py`, `lm_optimizer/cli/main.py`.
- **Advisories:** PYSEC-2026-4403 (hash collision in `loads`), 4404/4406 (heap overflow in `dumps`), 4405 (use-after-free in `loads` of a released memoryview).
- **Reachability:** `loads` only reads checkpoint files written by the app itself; `dumps` serialises payloads that can embed model output. Impact is local crash/memory corruption (DoS), not remote compromise.
- **Status:** 3.13.0 is the latest PyPI release - no fix exists. Monitor upstream; do not pin an older version (also vulnerable).

### F-06 - Self-updater applies unsigned downloads (Medium) - REMAINING
- **Files:** `lm_optimizer/services/updater.py` (`apply_update`).
- **Root cause:** a GitHub zipball is downloaded and used to replace the installation with only TLS + GitHub-account trust; no signature or published hash is verified.
- **Impact:** a compromised release/account or a MITM on the download path yields code execution. HTTPS mitigates the latter.
- **Plan (not implemented - needs release infrastructure):** publish a signed `SHA256SUMS` per release and verify it before extracting; or ship updates through the platform installer.

### F-07 - In-process `exec()` of model output during scoring (Low, latent) - REMAINING
- **Files:** `lm_optimizer/scoring/evaluator.py` (coding-task scoring).
- **Root cause:** model-generated code is compiled and executed in the web process with full user privileges, without the subprocess isolation that `services/code_runner.py` already implements.
- **Reachability:** `QualityEvaluator` is currently imported only by tests; the production coding-quality path goes through `services/quality.py` -> `code_runner` (subprocess, `-I`, minimal env, timeout). Latent risk if the evaluator is wired back in.
- **Impact:** a malicious or prompt-injected model answer could run arbitrary code as the user.
- **Plan (not implemented - behavior-sensitive):** route the coding-task scoring through `code_runner` and keep only the regex checks in-process; add a test that a `while True`/`os.remove` payload is contained.

### F-08 - Stored `api_token` setting is never enforced (Info) - REMAINING
- **Files:** `lm_optimizer/api/schemas.py`, `lm_optimizer/api/routes.py`, Web UI settings.
- The request-time check uses `LM_OPTIMIZER_API_TOKEN` from the environment; the token saved through the UI is unused, which can mislead an operator into thinking it protects the API.

### F-09 - GitHub Actions pinned by tag, `npx eslint@8` unpinned (Info) - REMAINING
- **Files:** `.github/workflows/ci.yml`.
- Actions (`checkout@v4`, `setup-python@v5`, `setup-uv@v5`, `setup-node@v4`, `upload-artifact@v4`) are not pinned to commit SHAs; CI downloads `eslint@8` at runtime. Least-privilege `permissions: contents: read` is already correct.

### F-10 - No Host-header validation on the local server (Low) - REMAINING
- **Files:** `lm_optimizer/api/main.py`.
- Loopback is the only trusted-client criterion, so a DNS-rebinding page could reach mutations; CORS correctly blocks cross-origin reads (verified dynamically). Single-user local tool, low practical impact. Plan: reject requests whose `Host` is not loopback when bound to loopback.

### F-11 - `connect_lm_studio(url)` lets the API issue requests to an arbitrary URL (Info, by design)
- The endpoint exists to configure the LM Studio URL; combined with F-10 it is a mild SSRF primitive. No change recommended beyond the Host-header fix.

### F-12 - Unvalidated `job_id` reached `shutil.rmtree` (High) - FIXED
- **Files:** `lm_optimizer/api/routes.py` (`DELETE /api/duels/{job_id}` -> `_duel_files_dir`).
- **Root cause:** the path parameter was joined straight onto `results/sandbox/` and recursively deleted with no traversal guard - `DELETE /api/duels/..%5Cvictim` deleted an arbitrary sibling directory.
- **Evidence:** code review; the row-existence check happens *after* the delete, so any id triggers it.
- **Remediation:** strict id validation (`[A-Za-z0-9_-]{1,64}`) before any filesystem work.
- **Verification:** regression test `test_duel_delete_rejects_a_traversing_id` asserts 400 and that the target file survives.

### F-13 - `ollama-defaults` path resolver allowed `..` and backslashes (Medium) - FIXED
- **Files:** `lm_optimizer/services/ollama_defaults.py` (`resolve_ollama_defaults_path`), reached by `GET /api/ollama-default` and `POST /api/ollama-default/restore`.
- **Root cause:** only `:` and `/` were rewritten, so a crafted `model_id` escaped `~/.ollama/optimizer-defaults` and the endpoints read (and could write) JSON files elsewhere.
- **Remediation:** reject `.`/`..` segments and backslashes, raising `DefaultsError` (mapped to 400 by the routes).
- **Verification:** new `tests/test_ollama_defaults.py` - 9 cases; normal ids (`llama3:8b`, `library/llama3`) still resolve inside the defaults directory.

### F-14 - Duel HTML served same-origin without the sandbox CSP (Medium) - FIXED
- **Files:** `lm_optimizer/api/main.py` (`GET /sandbox/files/{job_id}/{side}/index.html`).
- **Root cause:** model-written HTML was returned as `text/html` with no CSP, unlike every other artifact endpoint (which uses the opaque-origin `sandbox allow-scripts` policy). Scripts in the artifact could call the unauthenticated loopback API same-origin.
- **Remediation:** reuse `_artifact_headers()` from `routes.py`.
- **Verification:** regression test asserts the CSP is present and lacks `allow-same-origin`.

### F-15 - Unescaped `innerHTML` interpolations in the Web UI (Low) - REMAINING
- **Files:** `lm_optimizer/ui/static/js/ui.js` (model meta), `app.js`, `results.js`, `history.js`, `settings.js` (URL inside a `value=""` attribute).
- **Root cause:** most rendering goes through the escaping helpers, but several interpolations of API-sourced strings (model ids/names, statuses, profile names, stored URLs) are inserted raw. A model or setting name containing HTML would execute in the workspace origin.
- **Impact:** requires a crafted model name / stored value; the app is local. Documented instead of mass-rewritten - a full escaping pass touches many UI paths and needs visual regression tests.

### F-16 - Cross-origin mutations and WebSocket access from a visited web page (Medium) - FIXED
- **Files:** `lm_optimizer/api/main.py` (HTTP middleware), `lm_optimizer/api/websocket.py`.
- **Root cause:** loopback was the only trust criterion. A page the user visits can send *simple* cross-origin POSTs to `127.0.0.1:8080` (no CORS preflight; CORS only hides the response) and can open `ws://127.0.0.1` at will (WebSockets are not subject to the same-origin policy). CORS blocked reads but not side effects.
- **Evidence:** `POST /api/connect?url=...` with `Origin: https://evil.example.com` returned **200** before the fix; with the fix it returns **403**. WebSocket with an evil Origin was **accepted** before; after the fix the handshake is rejected with HTTP 403 while a loopback origin is accepted.
- **Remediation:** reject mutating HTTP requests whose `Origin` host is not loopback (regardless of client address), and reject WebSocket handshakes from non-loopback origins.
- **Verification:** regression tests `test_cross_origin_mutation_is_refused`, `test_non_loopback_origin_is_denied_even_from_loopback`; live probes above; 65 API/WS tests pass.

### False positives (documented, no action)
- Semgrep: SHA1 in `blender_mcp_agent._code_fingerprint` (dedupe fingerprint, not cryptography); Jinja2 without autoescape in `scripts/verify_prompt_tokens.py` (renders text for token counting, not HTML).
- SQL f-strings in `database/manager.py` migrations: column names and DDL are hardcoded constants.
- `os.system` / `pickle.loads` / `render_template_string` hits in `sandbox_lab.py`: deliberately vulnerable benchmark payloads used to score models.
- Gitleaks working-tree hits (12) are confined to gitignored local artifacts (`__pycache__/*.pyc`, `desktop/target`, `.superpowers`) - no tracked file is affected.

## E. Changes implemented

| File | Change |
|---|---|
| `lm_optimizer/services/sandbox_lab.py` | Quote-aware shell-metacharacter guard on allowlisted commands, closing the chaining bypass behind `shell=True`. |
| `tools/compare_models.py` | Screenshot fallback now runs an argv list instead of an interpolated shell string. |
| `lm_optimizer/services/blend_inspect.py` | Blender invoked with `--disable-autoexec`. |
| `lm_optimizer/services/blender_render.py` | Blender invoked with `--disable-autoexec`. |
| `lm_optimizer/api/routes.py` | `DELETE /api/duels/{job_id}` validates the id before `rmtree` (path traversal). |
| `lm_optimizer/api/main.py` | Duel `index.html` served with the opaque-origin sandbox CSP; mutating requests with a non-loopback `Origin` refused (403). |
| `lm_optimizer/api/websocket.py` | WebSocket handshakes from non-loopback origins refused. |
| `lm_optimizer/services/ollama_defaults.py` | Ollama defaults path rejects `..` segments and backslashes. |
| `uv.lock` (+ local `.venv`) | filelock 4.2.7 -> 4.6.1 (targeted upgrade only). |
| `tests/test_sandbox_lab.py` | Regression test for shell chaining behind an allowed executable (quoted `;` still allowed). |
| `tests/test_compare_models.py` | Regression test: fallback screenshot uses argv, never `shell`. |
| `tests/test_blender_render.py` | Regression tests: `--disable-autoexec` in render and inspect argv. |
| `tests/test_security_model.py` | Regression tests: duel-delete traversal rejected, artifact CSP present, cross-origin mutation refused. |
| `tests/test_websocket_security.py` | Regression test: non-loopback WebSocket origin denied even from loopback. |
| `tests/test_ollama_defaults.py` | New: model ids cannot escape the defaults directory. |
| `tests/test_moe_expert_cache_config.py` | Assert the exclusion property (`not expert_cache` in `-m`), not the exact addopts literal - the literal assertion broke after the pre-existing `live_unsloth` marker was added to `addopts`. |

No secrets were introduced, nothing was committed, and no dependency tree was upgraded beyond the single vulnerable package.

## F. Remaining risks

- **orjson advisories (F-05)** - no upstream fix; local DoS/memory-safety only.
- **Unsigned self-update (F-06)** and **in-process `exec` (F-07)** - need the plans above.
- **Host header (F-10)**, **unused `api_token` (F-08)**, **CI pinning (F-09)**.
- The MCP integrations (Blender MCP-Link, MCP-for-Blender) grant arbitrary code execution to the agent by design; their configuration lives outside this repository and was out of scope for fixes here.
- Model output is untrusted everywhere it is displayed; the UI uses escaping helpers extensively, but a full line-by-line XSS proof of every `innerHTML` site was not completed - manual review plus the artifact-origin CSP covers the highest-risk paths.
- Dynamic testing was limited to the local FastAPI app; the desktop (Rust) shell, the CLI workflows and MCP servers were reviewed statically only.

## G. Verification

1. **Secrets:** `gitleaks git .` - 523 commits scanned, no leaks. `gitleaks dir .` - 12 hits, all in gitignored local artifacts (see false positives).
2. **SAST:** Semgrep - 4 findings: 2 false positives, 2 fixed (F-02, F-03).
3. **Dependencies:** OSV-Scanner on `uv.lock` - filelock (30), orjson (4). pip-audit before: 34 vulns / 2 packages; after the filelock upgrade: **4 vulns / 1 package (orjson only)**.
4. **Trivy:** `fs` scan - no secrets, no misconfigurations, only the filelock CVEs from the lockfile.
5. **Tests:** baseline full suite before changes: 2282 passed, 2 failed, 1 skipped - both failures caused by the pre-existing uncommitted `addopts` change, fixed in `tests/test_moe_expert_cache_config.py`. Focused suites after all fixes: **112 passed** (`test_sandbox_lab`, `test_sandbox_runner`, `test_security_model`, `test_ollama_defaults`, `test_compare_models`, `test_blender_render`, `test_moe_expert_cache_config`). Final full suite after every change: **2299 passed, 1 skipped, 8 deselected** in 3:39.
6. **Lint gate:** `ruff check --select F821` on every changed file - clean.
7. **Dynamic smoke test** of the Web UI at `127.0.0.1:8080`: `GET /api/version` 200; `GET /api/settings` masks `api_token` and `unsloth_api_key` (both `""`); `GET /api/sandbox/files?file_path=../../pyproject.toml` -> 403; `GET /api/prism/output/..%2F..%2Fpyproject.toml` -> 404; CORS preflight from `https://evil.example.com` -> 400 without `Access-Control-Allow-Origin`, from `http://127.0.0.1:8080` -> 200 with it.
8. **Origin enforcement (F-16):** `POST /api/connect` with `Origin: https://evil.example.com` -> 403 after the fix (200 before); loopback and no-origin requests pass the middleware. WebSocket probe: evil origin -> HTTP 403, loopback origin -> accepted.

## H. Recommendations

1. Route coding-task scoring through `code_runner` (subprocess isolation) - highest-value code change left.
2. Sign release artifacts and verify them in `updater.py`.
3. Pin GitHub Actions to commit SHAs and the ESLint version in CI; add Gitleaks + OSV + Semgrep jobs with least privilege.
4. Enforce (or remove) the stored `api_token`; validate the `Host` header on the loopback server.
5. Track orjson upstream; re-audit when a fixed version ships.
6. Run Nuclei against a local deployment once the app has a maintained template set, and consider an isolated pentest (Shannon/Strix) after explicit approval.
