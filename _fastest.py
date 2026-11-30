import json, urllib.request
d = json.load(urllib.request.urlopen('http://127.0.0.1:8080/api/runs?limit=500', timeout=20))
best = {}
for r in d['runs']:
    m = r['model']['id'] if isinstance(r['model'], dict) else r['model']
    tps = r.get('best_gen_tok_s')
    if tps and (m not in best or tps > best[m]):
        best[m] = tps
for m, v in sorted(best.items(), key=lambda x: -x[1]):
    print(f"{v:6.2f} tok/s  {m}")