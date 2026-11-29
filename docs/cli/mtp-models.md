# `lab mtp-models` — prehľad modelov s MTP

Read-only príkaz. **Nenačítava žiadny model a nespúšťa test.** Vypíše, ktoré
modely sú na disku, ktoré majú vstavané MTP a ktoré už majú A/B výsledok.

```bash
python -m lm_optimizer lab mtp-models
python -m lm_optimizer lab mtp-models --all
python -m lm_optimizer lab mtp-models --json
```

| Option | Meaning |
|---|---|
| `--all` | zahrnúť aj historické/off-disk modely (predvolene len modely z `lms ls --json`) |
| `--json` | strojovo čitateľný výstup namiesto tabuľky |

## Stĺpce

- **Model** — `modelKey` z LM Studio.
- **On disk** — či je model v aktuálnom `lms ls --json`.
- **GB** — veľkosť modelu.
- **MTP** — `yes` / `no` / `unknown`. `unknown` znamená, že v zdrojoch nie je
  záznam; príkaz to nikdy nehodnotí ako `no`.
- **Tested** — či existuje `results/mtp-ab-*.json`.
- **Speedup** — z posledného platného reportu (`comparison_valid=True`).
- **Recommendation** — `keep MTP on` pri speedup > 1, `keep MTP off` pri < 1,
  inak `not tested`.
- **Next command** — presný príkaz na spustenie A/B pre vybraný model. Ak sa
  dá, vygeneruje sa aj config z nameraného CLI configu v DB do
  `data/mtp-configs/<model>.json`.

## Zdroje dát

1. `lms ls --json` — modely reálne na disku.
2. `~/.lmstudio/.internal/gguf-metadata-cache.json`, prípadne záloha
   `.local-tools/cache-backup-*/gguf-metadata-cache.json` — pole
   `metadata.supportsMtp`. GGUF súbory samy o sebe MTP kľúč nemajú.
3. `results/mtp-ab-*.json` — existujúce výsledky A/B.
4. `data/optimizer.db` — namerané konfigurácie s `gpu_ratio` pre odporúčaný
   config.

LM Studio cache je read-only; príkaz ho nemení. Ak chýba, použije sa záloha,
a ak chýba aj tá, MTP sa zobrazí ako `unknown`.

## Poznámky

- `thinkingmachines/inkling-2-mini` a `nvidia-nemotron-3.5-bolt-74b-a9b` sú v
  predvolenom zozname vynechané (lokálne poznámky: freezy, resp. model už nie
  je inštalovaný); objavia sa len s `--all`.
- Príkaz nerobí dávkové testy. Vyberieš model, spustíš zobrazený príkaz a MTP
  A/B sa spustí cez existujúci `lab mtp`.
