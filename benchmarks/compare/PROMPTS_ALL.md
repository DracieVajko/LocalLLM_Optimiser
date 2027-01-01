# All frontier prompts

Paste one prompt per conversation. Do not add follow-ups, do not ask for
a different design. Save each answer with the importer below.

## email_write

Save the answer as `email.txt` via:

```powershell
python tools/compare_models.py --provider chatgpt --task email_write --clipboard
```

Prompt:

```text
You are an executive assistant. A client meeting just happened. Here is the meeting transcript:

Alice (client): 'We need the new dashboard by end of Q3. The current version is too slow and the export feature is broken.'
Bob (PM): 'Understood. We'll prioritize the dashboard and fix the export. Can we have a demo by next Friday?'
Alice: 'Yes, that works. Also, please send us the updated timeline.'
Bob: 'Will do. I'll send it by Wednesday.'

TASK 1: Write a 3-5 sentence summary of the meeting (key decisions and next steps). Output it under a heading '## Summary'.

TASK 2: Write a professional follow-up email to Alice based on the summary. Include a Subject line, a greeting, a body with the next step and a concrete deadline, and a closing. Output it under a heading '## Email'. Output only the two sections, no extra text.
```

## language_puzzle

Save the answer as `language.txt` via:

```powershell
python tools/compare_models.py --provider chatgpt --task language_puzzle --clipboard
```

Prompt:

```text
You are a linguist. Answer each of the following 12 questions. For each, give ONLY the correct form, no explanation.

1. Slovak declension: genitive singular of 'dieťa' (child).
2. Slovak declension: instrumental plural of 'mesto' (city).
3. English: past tense of 'run'.
4. English: third-person singular present of 'go'.
5. German: genitive singular of 'das Kind' (the child).
6. French: passe compose of 'aller' (to go) for 'je'.
7. Spanish: preterito perfecto of 'hablar' (to speak) for 'yo'.
8. Italian: passato prossimo of 'andare' (to go) for 'io'.
9. Russian: genitive singular of 'kniga' (book).
10. Chinese: measure word (classifier) for 'book'.
11. Japanese: past tense of 'taberu' (to eat).
12. Arabic: plural of 'kitab' (book).

Keep any pronoun the question asks for (for example 'je' in French). Answer in the language's normal script; a Latin transliteration counts too.

Output format: numbered list 1-12, one answer per line, each line starting with its number. No extra text.
```

## minecraft_world

Save the answer as `index.html` via:

```powershell
python tools/compare_models.py --provider chatgpt --task minecraft_world --clipboard
```

Prompt:

```text
Create an original block-building game on a floating island in a single HTML file with Three.js. Give it its own name, look and colors, draw your own block textures, and make it beautiful and detailed. The player can look around, zoom, place blocks and destroy blocks, and the island is visible as soon as the page opens.
```

## company_website

Save the answer as `index.html` via:

```powershell
python tools/compare_models.py --provider chatgpt --task company_website --clipboard
```

Prompt:

```text
Design a marketing website for "Northwind Studio", a fictional small design and engineering consultancy. Give it its own visual identity and specific, believable copy - it should not look like a generic template.

Put everything into one index.html that works offline: your own CSS, JavaScript and inline SVG graphics, as much as you like.

Visitors should find a navigation, a headline with a call-to-action button, the services, something about the studio, a testimonial, a contact form and a footer. Write real copy, and make it look good on a phone and on a desktop. Layout, style, sections and animations are up to you.

Output only the complete HTML document .
```

## research_synthesis

Save the answer as `output.txt` via:

```powershell
python tools/compare_models.py --provider chatgpt --task research_synthesis --clipboard
```

Prompt:

```text
Using ONLY the provided source documents below, answer: which load parameters does the LM Studio REST API v1 accept, what is the measured effect of MTP speculative decoding on a dense 27B, and how should the conflicting Q3/Q4 speed claim be resolved? Cite every claim by source name. If the sources do not answer something, say so explicitly.

Format your answer as clean Markdown: use '#' headings for the three questions, bullet lists ('- ') for claims under each heading, and **bold** for source names in citations. Do not wrap the answer in a markdown code fence.

SOURCE DOCUMENTS:
--- primary_official ---
The LM Studio REST API v1 exposes POST /api/v1/models/load with the parameters context_length, flash_attention, offload_kv_cache_to_gpu, eval_batch_size, physical_batch_size, parallel, context_checkpoints, num_experts and speculative_draft_max_tokens. Unknown keys are rejected with HTTP 400 unrecognized_keys before the model is loaded.

--- technical_secondary ---
The llama.cpp server exposes speculative decoding through --spec-type draft-mtp and the MTP head shipped with Qwen3.8 models. On a dense 27B at Q4_K_M the acceptance rate of n=3 drafts was about 73% and decode throughput rose from 31.2 to 40.3 tok/s on a V100.

--- outdated_source ---
Older guides state that a 27B Q4_K_M model needs 17.5 GB of VRAM and therefore cannot run on consumer cards at all. This guidance predates 3-bit quants and KV cache quantization.

--- conflicting_source ---
A community benchmark claims Q3_K_M is faster than Q4_K_M because the model is smaller, while another claims the opposite because Q3 requires more dequantization steps. Both were measured on Apple Silicon, where the Q3 kernel is known to be unusually slow.

--- irrelevant_source ---
A blog post about the history of the BASIC programming language describes how early microcomputers stored programs on cassette tapes.

END OF SOURCES.
```

## calendar_event

Save the answer as `calendar.json` via:

```powershell
python tools/compare_models.py --provider chatgpt --task calendar_event --clipboard
```

Prompt:

```text
Create one calendar event for a 45-minute project kickoff on 2026-11-10 starting at 10:00 Europe/Bratislava. Return ONLY a JSON object with title, start, end, attendees (alice@example.com and bob@example.com), and location 'Meet'. Use ISO 8601 datetimes with an explicit offset or Z (09:00Z, 10:00+01:00 and 10:00 mean the same instant here); the event lasts 45 minutes.
```
