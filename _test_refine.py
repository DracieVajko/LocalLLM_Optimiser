import asyncio
from lm_optimizer.services.context_sweep import refine_retrieval

async def probe(ctx, fill):
    # Simulate: retrieval works up to 24576, fails above
    return {"ok": True, "retrieval": ctx <= 24576}

async def main():
    r = await refine_retrieval(probe, 65536, step=1024, fill_ratios=(0.1, 0.5, 0.9))
    print("max:", r["max_retrieval_context"], "fail:", r["failed_boundary"])
    print("probes:", len(r["probes"]))

asyncio.run(main())