# Security Audit Report — LLMOptimiser

- **Dátum auditu:** 2026-12-22 (doplnené 2026-12-23 a 2026-12-26)
- **Workspace:** `D:\AI\Projekty\LLMOptimiser`
- **Branch:** `main` (revízia `3847300` + necommitnuté zmeny tohto auditu; `PUSH = no` → iba lokálne commity)
- **Auditor:** automatizovaný agent (AppSec / DevSecOps)
- **Predchádzajúci audit:** 2026-12-15 (`SECURITY_AUDIT_REPORT.md` pôvodná verzia, zachované zistenia sú nižšie aktualizované)

## Doplnok 2026-12-26 (verzia 1.10.0)

Tento oddiel je novší ako zvyšok správy. Kde sa líšia, platí tento.

| Závažnosť | Zistenie | Stav |
|---|---|---|
| High | Aktualizátor v engine prepisoval program archívom bez kontrolného súčtu | Opravené: engine sám seba nemení. Aktualizuje okno, len z GitHub Releases tohto projektu, cez HTTPS a po overení SHA-256; archív s odkazmi alebo cestou mimo priečinka sa odmietne. |
| Medium | Zmeny cez API prijímali každý `Origin` z tohto počítača bez ohľadu na port, CORS natrvalo dôveroval portu 8080 | Opravené: adresa aj port musia sedieť, rovnako pri WebSockete; CORS je preč. |
| Medium | V režime vzdialeného prístupu sa token nežiadal pri čítaní | Opravené: token treba na každé volanie API, porovnáva sa v konštantnom čase. |
| Medium | Kľúč Unsloth bol v databáze ako obyčajný text a v okne viditeľný pri písaní | Opravené: vo Windows šifrovaný cez DPAPI, API ho nikdy nevráti, pole je skryté. Na macOS a Linuxe je databáza čitateľná len pre vlastníka (0600), kľúč v nej ostáva nezašifrovaný. |
| Medium | Windows hľadal pomocné programy (`git`, `nvidia-smi`, `taskkill`, Python) aj v aktuálnom priečinku | Opravené: používajú sa len absolútne cesty z `PATH`. |
| Low | Nastavenia prijímali neplatné hodnoty, aj inú adresu než tento počítač | Opravené: rozsahy, len `http`/`https`, bez hesla v adrese, počúva sa len lokálne. |
| Low | Uloženie výstupu modelu mohlo prepísať existujúci súbor | Opravené: vytvorí sa nový názov. |
| Low | Stránka nemala CSP | Opravené, ale `script-src` ostáva `'unsafe-inline'`, lebo stránka je jeden veľký vložený skript. |

**Ostáva:** súbory na stiahnutie nie sú podpísané plateným certifikátom, preto
Windows a macOS pri prvom spustení varujú. Kontrolný súčet leží vedľa archívu na
GitHube, takže chráni pred poškodeným súborom, nie pred ukradnutým účtom GitHub.
Vygenerovaný kód sa spúšťa ako samostatný proces s časovým limitom a čistým
prostredím, nie v skutočnom sandboxe: s právami prihláseného používateľa.
Program bežiaci pod rovnakým používateľom vie čítať všetko, čo LLMOptimiser.

**Kontroly:** gitleaks (celá história) 0, osv-scanner: `uv.lock` 0; `Cargo.lock` 0 zraniteľností a 3 informačné oznamy
„unmaintained“ (`zvariant`, `zvariant_derive`, `zbus_names`; RUSTSEC-2026-0370 až 0372; iba Linux,
cez prístupnosť v eframe, oprava príde až s novou verziou eframe),
trivy 0, semgrep `p/python` 3 nálezy: známy `shell=True` so zoznamom povolených
príkazov a dvakrát spustenie balíka v testovacom skripte `packaging/smoke_test.py`.

## A. Executive summary

LLMOptimiser je lokálny nástroj (FastAPI + Jinja2 Web UI, Typer CLI, SQLite, klienti na LM Studio / Ollama / llama.cpp / Unsloth / Blender), štandardne viazaný na `127.0.0.1`. Architektúra zostáva dobrá: všetky súborové endpointy používajú `resolve()` + `relative_to()`, generované HTML beží v opaque-origin CSP, WebSocket aj mutujúce HTTP požiadavky kontrolujú `Origin`, remote bind vyžaduje explicitný opt-in a token, CI má least-privilege permissions a v histórii ani v trackovaných súboroch nie sú tajomstvá.

Tento audit našiel a odstránil **kritickú/high zraniteľnú závislosť `orjson 3.13.0`** (bez dostupného fixu): závislosť bola úplne odstránená a nahradená štandardným `json` v checkpoints, pause-flagoch a CLI reportoch (OSV po zmene: 0 nálezov). Pridal sa **Host-header guard** proti DNS rebindingu (live overené: `Host: evil.example.com` → 400) a odstránený nález SHA-1 fingerprintu (SHA-256). UI prešlo Playwright + axe kontrolou (WCAG 2.2 AA, 0 violations po opravách kontrastu a accessible name). Zostávajúce riziká sú už len architektonické (unsigned self-updater a legacy `innerHTML` sinky) — in-process `exec` v scoring evaluatore bol presunutý do subprocess runnera, mŕtvy uložený `api_token` bol odstránený z UI/API a GitHub Actions sú pinované na commit SHA.

## B. Scan coverage

| Nástroj | Verzia | Režim | Rozsah / výsledok |
|---|---|---|---|
| Gitleaks | 8.30.1 | git history + working tree | História: 0 nálezov. Working tree: všetky nálezy iba v ignorovaných lokálnych artefaktoch (`.superpowers/`, `desktop/target/`, `results/`, `__pycache__/`, vlastný JSON report v `data/`); **0 v trackovaných súboroch**. |
| Semgrep | 1.189.0 | `p/python`, `--metrics off` | 225 sledovaných súborov. Pred: 4 nálezy (1× SHA-1, 1× shell=True, 1× Jinja autoescape, 1× subprocess tainted env). Po: 3 nálezy (2 false positives + 1 akceptovaný `shell=True` s allowlist guardom). |
| Trivy | 0.77.0 | `fs` — vuln, secret, misconfig | `desktop/Cargo.lock`, `uv.lock`: 0 vulnerabilities, 0 secrets, 0 misconfigurations. |
| OSV-Scanner | 2.7.1 | `scan source -L uv.lock` | Pred: 8 advisory záznamov pre `orjson 3.13.0` (4 unikátne GHSA: 1 Critical, 2 High, 1 Moderate). Po odstránení orjson: **0 vulns**. |
| pytests | 9.x | plná suite | Baseline: **2364 passed, 1 skipped, 13 deselected**; po zmenách: **2366 passed, 1 skipped, 13 deselected**. |
| Playwright + axe-core | globálny Playwright, axe-core | Chromium headless, 1440×900 + 390×844 | 14 views, 0 console/page errors, 0 axe violations (light, desktop + mobile) po opravách. |
| Desloppify | 1.0.1 | `scan --path .` | Strict 73.4 → 73.4 (objective 86.6, overall 74.5); `next` queue prázdna; 5 fixnutých/stale review položiek resolvnutých; `skills/` vylúčené ako vendored third-party. Cieľ 85 nedosiahnutý (subjektívne review položky vyžadujú LLM review, ktorý nebol povolený). |

**Nespustené / nedostupné:** Nuclei (nemáme overenú template sadu), Shannon / Strix / XBOW / PentestGPT (`ACTIVE_PENTEST = no`), Docker/container scan (bez Dockeru), live sandbox behy s LM Studio (testy sú mock-based; sieťové/LLM behy sa v tomto audite nespúšťali). `scripts/testing-suite-on-demand.sh` zo skills kolekcie nebol v tomto workspace dostupný; UI testing bol vykonaný priamo cez Playwright + axe-core.

## C. Findings summary

| Severity | Initial | Fixed | Remaining |
|---|---:|---:|---:|
| Critical | 1 | 1 | 0 |
| High | 2 | 2 | 0 |
| Medium | 2 | 1 | 1 |
| Low | 2 | 1 | 1 |
| Informational | 4 | 3 | 1 |

Do počtov sú zahrnuté len overené nálezy tohto auditu; staršie zistenia z 2026-12-15 sú v sekcii D samostatne označené.

## D. Detailed findings

### SEC-2026-12-001 — orjson: Critical heap buffer overflow pri `dumps` (GHSA-x24x-6cph-g679 / PYSEC-2026-4406) — FIXED
- **Súbory:** `pyproject.toml`, `uv.lock`, `lm_optimizer/storage/run_checkpoint.py`, `lm_optimizer/api/routes.py`, `lm_optimizer/cli/main.py`, testy.
- **Príčina:** `orjson==3.13.0` je najnovšia PyPI verzia a OSV advisories nemajú fixed verziu; kompaktný serializer mohol prepísať výstupný buffer pri uzatváraní vnorených polí.
- **Dôkaz:** OSV-Scanner baseline: 8 záznamov / 4 GHSA pre `orjson 3.13.0` (najvyššie Critical + 2× High + Moderate).
- **Remediation:** odstránená závislosť `orjson` z `pyproject.toml` a `uv.lock`; zápis/čítanie checkpointov, pause flagov a CLI reportov prešlo na štandardný `json` (`indent=2`, `ensure_ascii=False`, `default=str`); upravené testy (`test_web_pause_resume.py`, `test_resume_reconcile.py`).
- **Verifikácia:** `uv lock --check` OK (58 packages); OSV-Scanner po zmene: 0 vulns; Trivy: 0; plná pytest suite: 2366 passed.

### SEC-2026-12-002 — orjson: High hash collision / heap overflow (GHSA-8w9h-qcf8-jg86, GHSA-gxwc-9pfr-x84p) — FIXED
- Rovnaká závislosť a remediation ako SEC-2026-12-001; po odstránení orjson už nie je dosiahnuteľná.

### SEC-2026-12-003 — orjson: Moderate use-after-free pri `loads` (GHSA-xx49-6mph-j9xm) — FIXED
- Rovnaká závislosť a remediation ako SEC-2026-12-001.

### SEC-2026-12-004 — Chýbajúca validácia `Host` headeru pri loopback binde (DNS rebinding) — MEDIUM — FIXED
- **Súbory:** `lm_optimizer/api/main.py`, `tests/test_security_model.py`.
- **Príčina:** middleware kontroloval iba `request.client.host` a `Origin`; DNS-rebinding stránka vie poslať request na `127.0.0.1` s cudzím `Host` headerom.
- **Remediation:** `_host_header_allowed()` — keď je server viazaný na loopback (`config.web_ui.host`), acceptuje iba `127.0.0.1`, `localhost`, `::1`, prázdny Host alebo testovací `testserver`; inak vracia 400 `invalid Host header`. Remote bind zostáva povolený (chránený tokenom/opt-in).
- **Verifikácia:** nové testy `test_foreign_host_header_is_refused_on_loopback_bind`, `test_foreign_host_header_allowed_when_bound_remotely`; live: `curl -H "Host: evil.example.com" /api/version` → **400**, `Host: 127.0.0.1:8099` → 200; plná suite passed.

### SEC-2026-12-005 — SHA-1 fingerprint v Blender MCP agentovi — LOW (nekryptografické, hardening) — FIXED
- **Súbory:** `lm_optimizer/services/blender_mcp_agent.py` (`_code_fingerprint`), `lm_optimizer/services/sandbox_lab.py` (`_stable_custom_id`).
- **Remediation:** `hashlib.sha1` → `hashlib.sha256` v oboch (fingerprinty/IDs, nie bezpečnostný hash).
- **Verifikácia:** Semgrep po zmene už SHA-1 nález nehlási; Blender MCP testy prešli.

### SEC-2026-12-006 — Uložený `api_token` v Settings sa nevynucuje — INFO — FIXED
- **Súbory:** `lm_optimizer/api/schemas.py`, `routes.py`, Web UI.
- **Popis:** request-time middleware používa env `LM_OPTIMIZER_API_TOKEN`; token uložený cez UI bol maskovaný pri čítaní, ale nikdy sa nevynucoval.
- **Remediation:** mŕtve pole odstránené z Web UI (Settings → Endpoints aj CLI & scripts); `PUT /api/settings` pole `api_token` ignoruje a nikdy ho neukladá; jediná auth zostáva `LM_OPTIMIZER_API_TOKEN`.
- **Verifikácia:** nový test `test_legacy_api_token_is_ignored_on_save`; `tests/test_settings_api_roundtrip.py` prešiel.

### SEC-2026-12-007 — Unsigned self-updater — MEDIUM — REMAINING
- **Súbor:** `lm_optimizer/services/updater.py`.
- **Popis:** GitHub zipball sa aplikuje bez podpisu/hash verifikácie (iba TLS + GitHub trust). Vyžaduje release infra (podpísaný `SHA256SUMS`); bez nej sa nedá bezpečne doručiť. Ponechané ako odporúčanie.

### SEC-2026-12-008 — In-process `exec()` modelového výstupu v scoring evaluator — LOW (latent) — FIXED
- **Súbor:** `lm_optimizer/scoring/evaluator.py`.
- **Popis:** `scoring/evaluator.py` používal in-process `compile()` + `exec()` pre coding task.
- **Remediation:** obe vetvy teraz volajú `services.code_runner.run_find_duplicates` (izolovaný subprocess s timeoutom, skryté behaviourálne prípady aj O(n) performance budget); in-process `exec` bol z evaluatora odstránený.
- **Verifikácia:** nový test `test_legacy_scoring_evaluator_isolates_coding_execution` (správny kód prejde, nekonečný cyklus vráti 0 a nespadne do timeoutu testu); `tests/test_code_runner_hidden.py` prešiel.

### SEC-2026-12-009 — `subprocess.Popen(..., shell=True)` v sandbox runneri — LOW — ACCEPTED / REMAINING
- **Súbor:** `lm_optimizer/services/sandbox_runner.py:333`.
- **Dôkaz:** Semgrep `python.lang.security.audit.subprocess-shell-true`.
- **Mitigácia:** príkaz nepochádza z modelového textu ale z task definícií; pred spustením prechádza `SandboxPolicy.is_command_allowed()` s allowlistom a quote-aware shell-metacharacter guardom (`_has_shell_metacharacters`, testované 8 payloadmi). `shell=True` je potrebný pre cross-platform spúšťanie príkazov (Windows `.cmd`/`.bat`). Ponechané ako akceptované riziko, bez skrytia nálezu.

### SEC-2026-12-010 — Semgrep false positives — INFORMATIONAL — REMAINING (FP)
- `scripts/verify_prompt_tokens.py:76` — Jinja2 bez autoescape: renderuje text pre token counting, nie HTML; žiadny XSS sink.
- `tools/preview_blender.py:359` — subprocess s `blender` cestou z CLI/env; lokálny dev nástroj, argumenty sú argv list bez shellu (`shell=False`), žiadny shell injection.

### Predchádzajúce zistenia (2026-12-15) — stav po tomto audite
- F-01 filelock, F-02 shell chaining, F-03 compare_models shell, F-04 Blender `--disable-autoexec`, F-12 duel delete traversal, F-13 ollama defaults traversal, F-14 duel HTML CSP, F-16 cross-origin/WebSocket: **overené, stále opravené** (testy prešli).
- F-05 orjson: **teraz vyriešené odstránením závislosti** (SEC-2026-12-001..003).
- F-10 Host header: **teraz vyriešené** (SEC-2026-12-004).
- F-15 `innerHTML` interpolácie v legacy JS: zostáva akceptované nízke riziko (väčšina renderov používa `esc()`; plošný prepis by si vyžiadal vizuálne regresné testy).
- F-09 GitHub Actions pinning: **vyriešené** — všetky actions pinované na commit SHA a ESLint na `8.57.1`. Pridanie security jobov (Gitleaks/OSV/Semgrep) do CI zostáva odporúčaním.

## E. Changes implemented

| Súbor | Zmena |
|---|---|
| `pyproject.toml`, `uv.lock` | Odstránená zraniteľná závislosť `orjson`; lock pregenerovaný (58 packages). |
| `lm_optimizer/storage/run_checkpoint.py` | `orjson` → štandardný `json` (checkpoint serializácia/čítanie). |
| `lm_optimizer/api/routes.py` | pause-flag zápis cez `json.dumps().encode()`; odstránený `import orjson`; whitespace normalizácia. |
| `lm_optimizer/cli/main.py` | ladder report a pause-flag cez `json`; whitespace normalizácia. |
| `lm_optimizer/api/main.py` | Host-header validácia (`_host_header_name`, `_host_header_allowed`, 400 pri cudzom Host); whitespace normalizácia. |
| `lm_optimizer/services/blender_mcp_agent.py` | SHA-1 fingerprint → SHA-256. |
| `lm_optimizer/ui/templates/workspace.html` | Oprava WCAG kontrastu (`--muted` stmavnené), accessible name search triggera (samostatný `search-kbd-hint`, `aria-label`), odstránený inline color na model avataroch; UI redesign z predchádzajúceho commitu. |
| `lm_optimizer/scoring/evaluator.py` | Coding evaluator presunutý z in-process `exec` do `code_runner.run_find_duplicates` subprocessu. |
| `lm_optimizer/api/routes.py`, `workspace.html` | Odstránené mŕtve `api_token` pole z UI; `PUT /api/settings` ho ignoruje (env token je jediná auth). |
| `.github/workflows/ci.yml` | Actions pinované na commit SHA, `dtolnay/rust-toolchain` s `toolchain: stable`, ESLint `8.57.1`. |
| 7 veľkých `.py` súborov | Odstránený blank-line bloat (ruff format + kolaps prázdnych riadkov mimo multiline stringov): `api/main.py`, `api/routes.py`, `cli/main.py`, `cli/result_view.py`, `services/model_judge.py`, `services/orchestration/optimizer.py`, `services/test_manager.py`. |
| `lm_optimizer/tests/test_web_pause_resume.py`, `test_resume_reconcile.py` | Prispôsobené stdlib `json` (bez orjson). |
| `tests/test_security_model.py` | Nové regresné testy pre Host-header ochranu. |

**Bezpečnostne relevantné zmeny v prostredí:** žiadne zmeny mimo workspace; `data/security-scan-baseline/` a `data/audit_notes_2026-12-22.md` sú lokálne ignorované artefakty (necommitované). Žiadne tajomstvá neboli zverejnené ani rotované.

## F. Remaining risks

- Unsigned self-updater (SEC-2026-12-007) — vyžaduje release signing infra.
- `shell=True` v sandbox runneri (akceptované, SEC-2026-12-009).
- Legacy `innerHTML` sinky v starších `static/js` (F-15) — akceptované nízke riziko.
- CI actions sú pinované; security joby (Gitleaks/OSV/Semgrep) ešte nie sú súčasťou CI.
- Desloppify: 1324 otvorených položiek (väčšina review/backlog), strict 73.4/100 (< target 85); subjektívne dimenzie sú `[stale]` a neboli re-reviewované (vyžaduje LLM review, ktorý by posielal kód mimo workspace).
- UI axe beh bol vykonaný v light režime (desktop + mobile); dark režim bol overený screenshotom, nie samostatným axe behom.

## G. Verification

1. **Secrets:** `gitleaks detect --source .` (história) → 0 findings; `gitleaks detect --no-git` (worktree) → všetky nálezy v ignorovaných lokálnych artefaktoch, 0 v `git ls-files`.
2. **SAST:** `semgrep scan --config p/python --metrics off ...` pred: 4 findings; po: 3 (2 FP + 1 akceptovaný).
3. **Dependencies:** OSV-Scanner `uv.lock`: pred 8 (orjson), po 0. Trivy fs (Cargo.lock + uv.lock): 0 vulns/secrets/misconfig.
4. **Tests:** `.venv/Scripts/python.exe -m pytest -q` → **2366 passed, 1 skipped, 13 deselected** (264 s; + nové testy v 2026-12-23 hardening commite); `ruff check --select F821` → clean; `uv lock --check` → OK; node `--check` na všetkých `static/js/*.js` aj inline skripte `workspace.html` → OK.
5. **UI (Playwright + axe):** 14 views navigovaných bez console/page chýb; `document.documentElement.scrollWidth == 390` na mobile 390×844; palette Ctrl+K, Settings taby, theme toggle, model detail všetky funkčné; axe s tagmi `wcag2a, wcag2aa, wcag21a, wcag21aa, wcag22aa`: **0 violations** na Overview (desktop/mobile) a Settings (desktop). Screenshoty a JSON report: `data/security-scan-baseline/ui/`.
6. **Live probes (localhost:8099):** `/api/version` 200; `Host: evil.example.com` → 400; `POST /api/connect` s `Origin: https://evil.example.com` → 403; sandbox/files & sandbox/image traversal → 403; prism/output traversal → 404; static traversal → 404; DELETE duel s traversal ID → 400; WebSocket s cudzím Origin → HTTP 403, loopback Origin → accepted; `/api/settings` maskuje `api_token` a `unsloth_api_key` (prázdne hodnoty).
7. **Desloppify:** baseline `status` strict 73.4 / objective 86.7 / overall 74.5; po zmenách scan: strict 73.4 / objective 86.6 / overall 74.5; `desloppify next`: Queue 0 items; 5 review položiek resolve-nutých s dôkazom (whitespace bloat, WebSocket token, llamacpp exports, unused heavy deps, version drift); `skills` vylúčené ako vendored. `desloppify` test-health detektor vyžaduje `ruff` na PATH — rescan prebehol s `.venv/Scripts` v PATH (test health 64.3%).

## H. Recommendations

1. Podpísať release artefakty (`SHA256SUMS` + podpis) a verifikovať ich v `updater.py`.
2. Presmerovať `scoring/evaluator.py` coding scoring cez `code_runner` subprocess.
3. Vynucovať uložený `api_token` alebo ho z UI odstrániť.
4. Pinovať GitHub Actions na commit SHA a ESLint verziu; pridať Gitleaks/OSV/Semgrep CI job.
5. Dokončiť XSS escaping pass v legacy `ui/static/js/*.js` a pridať ESLint pravidlo.
6. Re-review subjektívnych dimenzií desloppify s lokálnym/odsúhlaseným review modelom a pokračovať v backlogu na strict 85+.
7. Po vydaní fixu alebo pri ďalšom rozšírení závislostí znovu spustiť OSV/Trivy; orjson už nie je súčasťou projektu.
