from pathlib import Path
t=Path('lm_optimizer/api/routes.py').read_text(encoding='utf-8')
print('min_speed in payload:', "payload.get(\"min_speed\")" in t)
print('min_speed in _run_sandbox_job:', "min_speed: float" in t)