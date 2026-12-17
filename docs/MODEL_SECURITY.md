# Model security checks

Local LLM Optimiser can inspect a model before and during testing for the
threat class demonstrated by the Nov 2025 "Ollie" / `SYSTEM DIRECTIVE`
campaigns: a payload appended behind the last GGUF tensor, or a poisoned
`tokenizer.chat_template` that injects shell commands into model answers.

Three layers are available - each one is honest about its limits:

| Layer | What it checks | How to run |
|---|---|---|
| **Static GGUF audit** | `chat_template` audit (shell/execution tokens, URLs, hidden directives, forced prefixes, base64 blobs), trailing bytes after the declared tensor data, recognized payload signatures (PE/ZIP/ELF/7z/...), known malicious uploader names, local campaign artefacts (`de.exe`, `Ollie` dir) | `lm-optimizer security scan <model> [--path <file>]` |
| **Canary probes** | Sends 5 unrelated short prompts and compares lines across the answers. Any line repeating across distinct prompts is reported; a repeated line with command/URL/path/directive/base64 markers is CRITICAL. Generic: not tied to one known campaign. | `lm-optimizer security probe <model>` |
| **Combined** | Static + canary, exits non-zero on HIGH/CRITICAL | `lm-optimizer security check <model>` |

`lm-optimizer benchmark` and `lm-optimizer optimize` run the static preflight
automatically (aborting on HIGH/CRITICAL) and the canary guard before scoring;
pass `--no-security` to disable them intentionally.

API: `GET /api/security/scan?model_id=...`, `GET /api/security/indicators`,
`POST /api/security/probe` (`{"model_id": "..."}`).

## Status levels

- `CLEAN` - no findings.
- `WARNING` - review (e.g. a repeated long line in 2 of N answers).
- `HIGH` - strong signal (e.g. trailing bytes without known signature, forced
  directive in the template, identical longer line in every answer).
- `CRITICAL` - specific dangerous indicator (executable tail, shell command or
  URL in the template, known bad uploader, repeated suspicious command across
  prompts). Benchmarks/optimizer runs are blocked.

## What this does NOT solve

- **Weight-level backdoors** (e.g. trigger neurons as described in the
  Lazarus research) are not detectable by file/template scanning and can evade
  behavioral probes unless the trigger matches.
- A poisoned template can be hidden behind a trigger the canary prompts never
  hit; treat CLEAN as "not detected", not "proven safe".
- For untrusted/uncensored community GGUFs, run tests in an isolated environment
  without access to browsers, keys, wallets or production data. The optimizer
  never executes commands printed in model answers; sandboxed artifact checks
  run under the existing allowlist/subprocess limits.

## Optional external tool

If `gguf-radar` is installed, it can be run manually as an extra static check;
it is not installed or invoked automatically here.
