# Use LLMOptimiser from an AI agent

Claude, OpenCode, Codex and other AI programs can run LLMOptimiser for you: see which
models you have, test them, follow the tests and explain the results. They talk to it
over MCP, the common way in which AI programs use tools.

## Let the agent set it up

Install LLMOptimiser, then give this to an agent that can run commands:

> Set up LLMOptimiser on this computer. Follow the section "For the agent" in
> https://github.com/DracieVajko/LocalLLM_Optimiser/blob/main/docs/AI_AGENTS.md
> Tell me what you found and ask me before you change the settings of a program.

After that, ordinary requests are enough, for example *"Test all my Unsloth models on the
text tasks and tell me which one is best"*.

## For the agent

1. Find the command. The rest of this page calls it `llmoptimiser-engine`.

   | Installed from | Command |
   |---|---|
   | Windows installer | `%LOCALAPPDATA%\Programs\LLMOptimiser\engine\llmoptimiser-engine.exe` |
   | Linux package | `/opt/llmoptimiser/engine/llmoptimiser-engine` |
   | Mac app | `/Applications/LLMOptimiser.app/Contents/Resources/engine/llmoptimiser-engine` |
   | Archive | `engine/llmoptimiser-engine` in the unpacked folder |
   | Source | `python -m lm_optimizer`, with the Python of its environment |

2. Run `llmoptimiser-engine agent doctor`. It changes nothing and prints JSON: hardware, the
   programs with models, components, free disk space, and `problems`, each with a `fix`.
3. Run `llmoptimiser-engine agent setup`. It prints what it would install, with the exact
   commands. Show that to the user and run it again with `--yes` when they agree.
   Profiles: `--profile minimal`, `recommended` (the usual one) or `full` (also Blender and CAD
   tools). Entries under `by_hand` are for the user.
4. If there is no model yet, ask which one and run
   `llmoptimiser-engine agent download <ollama or lm-studio> <model> --yes`.
5. Run `llmoptimiser-engine agent integrate`. It lists the AI programs on this computer and what
   it would change. When the user agrees, add `--write`; name one program instead of `all` to
   change only that one. A copy of each JSON settings file is kept, and `--remove --write` undoes
   it. Programs: `claude-desktop`, `claude-code`, `opencode`, `codex`, `cursor`, `windsurf`. For
   another program use the entry under `for_other_programs`. Start the AI program again.
6. For an online service, run `llmoptimiser-engine agent providers add <name> <address>`, then
   `agent providers set <name> --ask`: on Windows this opens a window where the user enters the
   key. Elsewhere the user runs `agent providers set <name>` in their own terminal.
   `agent providers test <name>` checks it for free.
   **Never ask for a key in the chat** and never put one into a command.

## Tools

| Tool | What it does |
|---|---|
| `get_status` | hardware, programs with models, connections, what is missing |
| `doctor` | the full check, with a fix for every problem |
| `install_components`, `download_model` | install a missing program or a model, after `confirm` |
| `find_best_settings`, `list_best_settings` | search the fastest good settings of a model, after `confirm` |
| `list_models`, `list_tests` | what can be tested, and with what |
| `start_tests` | queues models x tests and returns a batch id |
| `test_progress`, `cancel_tests` | follow or stop a batch |
| `list_results`, `compare_models`, `get_result` | results, ranking, and why a test failed |
| `set_engine_address` | a local program that uses another port |
| `add_api_connection` | an online or local server with an OpenAI-compatible API |

Tests run one at a time in a separate process. They go on when the chat or the AI program is
closed, and continue after a restart as soon as an agent asks for the status. Results are in
the normal history, so the window shows them too. In Unsloth the model is loaded with your
saved settings; if another program is using Unsloth, the test waits.

Installs, downloads and searches wait in the same queue, so nothing disturbs a running test.
Without `confirm` such a tool only answers with its plan.

A program that needs an address instead of a command can use `agent mcp --http`. It listens on
this computer only and needs the token from the file that it names.

## Online models

A connection needs a server that answers at `<address>/v1/models` and
`<address>/v1/chat/completions`. Services with other paths do not work. Speed measured online
includes the network, so these results are marked `frontier` and are not compared with your
hardware.

## What an agent cannot do

* **Spend money without you.** Tests with an online connection start only after you allowed them
  in the `agent providers set` command, which needs a person at a terminal. You also set how many
  tests a day are allowed (20 unless you change it). This limits the number of tests, not
  the price; set a spending limit at the service as well.
* **See a key.** No tool returns one. Windows encrypts the stored key for your account. On Mac
  and Linux it is in a database that only you can read; there, prefer
  `agent providers set <name> --key-env VARIABLE`, which reads the key from an environment variable.
* **Send a key elsewhere.** When the address of a connection changes, its key and permission are
  forgotten. An agent can move a local program only to an address on this computer.
* **Delete results or change the saved settings of a model.** There is no tool for it.
* **Install anything it likes.** Only the components in the list of `doctor` can be installed.

Every change that an agent asks for is written to `data/agent-audit.log`.

These limits apply to the tools. An agent that you also let run any command on this computer
has your rights, and no program can stop it from using them. Answers of tested models are passed
on as marked data, because such text can contain instructions aimed at the agent.
