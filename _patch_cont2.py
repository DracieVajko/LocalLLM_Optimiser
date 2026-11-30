from pathlib import Path
p = Path('lm_optimizer/cli/lab.py')
s = p.read_text(encoding='utf-8')

old = '''                return await _chat(
                    client,
                    lease.model,
                    prompt,
                    definition.max_output_tokens,
                    reasoning=reasoning,
                    images=images,
                )'''

new = '''                produced = await _chat(
                    client,
                    lease.model,
                    prompt,
                    definition.max_output_tokens,
                    reasoning=reasoning,
                    images=images,
                )
                # Continuation: if the reply looks truncated, keep asking.
                max_cont = 3
                for _ in range(max_cont):
                    if produced.strip().endswith("</html>") or produced.strip().endswith("```"):
                        break
                    if not produced.strip():
                        break
                    try:
                        extra = await _chat(
                            client,
                            lease.model,
                            "Continue the previous response from exactly where it "
                            "stopped. Output ONLY the remaining code/text, no "
                            "repetition. Previous output ended with:\\n" + produced[-200:],
                            definition.max_output_tokens,
                            reasoning=reasoning,
                            images=None,
                        )
                        if not extra.strip():
                            break
                        produced = produced + extra
                    except Exception:
                        break
                return produced'''

assert old in s, "generate block not found"
s = s.replace(old, new)
p.write_text(s, encoding='utf-8')
print("patched lab.py")