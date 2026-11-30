from pathlib import Path
t=Path('lm_optimizer/services/sandbox_runner.py').read_text(encoding='utf-8')
lines=t.splitlines()
for i in range(480,570):
    print(i+1, lines[i][:260])