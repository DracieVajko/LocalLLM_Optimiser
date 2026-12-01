from pathlib import Path
t=Path('lm_optimizer/services/sandbox_runner.py').read_text(encoding='utf-8')
lines=t.splitlines()
for i,l in enumerate(lines):
    if '_materialise' in l or 'write_text' in l or 'artifact' in l.lower()[:30]:
        print(i+1, l.strip()[:200])