# `lm_optimizer schedule` — plánovač testov

Plánovač beží v aplikácii, nie v Windows Task Scheduleri. Spúšťa úlohy sekvenčne, dodržuje job lock a pauzy.

```bash
python -m lm_optimizer schedule add --kind mtp --models qwen3.8-9b-distill \
  --at 2026-11-28T08:30 --post-action continue
python -m lm_optimizer schedule add --kind ladder --models qwen3.8-9b-distill \
  --daily 08:30 --param max_context=131072
python -m lm_optimizer schedule list --all
python -m lm_optimizer schedule quiet --enable --start 23:00 --end 06:00
python -m lm_optimizer schedule status
python -m lm_optimizer schedule daemon
python -m lm_optimizer schedule cancel <job-id>
python -m lm_optimizer schedule run-now <job-id>
```

## Triggery

- `--delay 2h30m` — relatívny čas od vytvorenia.
- `--at 2026-11-28T08:30` — jednorazovo v lokálnom čase. Ak sa oneskorí o menej ako 30 minút (plánovač bol vypnutý), spustí sa pri štarte; neskôr sa považuje za zmeškaný.
- `--daily 08:30` — denne.
- `--weekly 08:30 --days mon,wed` — vybrané dni v týždni.

## Pauzy

Nočné okno blokuje automatický štart. `optimize` sa bezpečne pozastaví cez existujúci pause flag. `ladder`, `sandbox` a `mtp` sa na začiatku pauzy **terminujú** a po jej skončení sa spustia od začiatku — rozpracované meranie sa stráca, čo je vedomá voľba.

Ak chceš konkrétny beh spustiť aj počas pauzy, pridaj `--force-during-quiet` alebo použi `run-now` (ten vždy znamená explicitný zámer a neposúva `next_run_at`).

## Akcie po úlohe

- `continue` (predvolené) — pokračovať ďalšou úlohou vo fronte.
- `stop_scheduler` — zastaviť plánovač, LM Studio nechať bežať.
- `stop_lms` — zastaviť LM Studio server.
- `exit_app` — ukončiť proces aplikácie.

Posledné dve sú vždy explicitnou voľbou, nikdy predvolené. Medzi úlohami sa vždy uvoľní načítaný model.

## Bezpečnosť

- Nikdy sa nespustia dva modely naraz; ak je obsadený host alebo existuje cudzí job lock, úloha zostáva `pending` a skúsa sa znova na ďalšom pollingu.
- Modely, ktoré nie sú v `lms ls --json`, sa preskočia; rovnako Inkling a 74b z lokálnych poznámok.
- Plánovač nič nestiahne a nemení LM Studio cache.

## API

Nový router: `GET/POST/DELETE /api/schedule/jobs`, `GET/POST /api/schedule/quiet`, `GET /api/schedule/status`, `POST /api/schedule/run-now/{id}`. Slúži pre budúcu WebUI kartu.

## Automatické spustenie s počítačom

```bash
python -m lm_optimizer schedule startup            # stav
python -m lm_optimizer schedule startup --install  # zapnúť pri prihlásení
python -m lm_optimizer schedule startup --uninstall
```

Na Windows sa vytvorí malý `.cmd` v používateľskom priečinku Startup, ktorý po
prihlásení spustí `schedule daemon`. Na Linuxe/macOS príkaz vypíše riadok pre
cron/systemd. Nočné hodiny („hodiny bez úloh") sa nastavujú zvlášť cez
`schedule quiet --enable`.
