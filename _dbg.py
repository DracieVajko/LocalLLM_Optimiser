from pathlib import Path
p = Path('lm_optimizer/services/sandbox_lab.py')
s = p.read_text(encoding='utf-8')
start = s.find('MINECRAFT_BASE_PROMPT = (')
end = s.find('def build_minecraft_prompt', start)
assert start >= 0 and end > start
b64 = Path('benchmarks/deepseek_agent/minecraft_world/textures/pixel_perfection/atlas.base64.txt').read_text(encoding='utf-8').strip()
# Minimal prompt with base64 but no tile layout
new_prompt = '''# Embedded Minecraft texture atlas (Pixel Perfection, CC BY-SA 4.0).
MINECRAFT_ATLAS_BASE64 = (
    "%s"
)

MINECRAFT_BASE_PROMPT = (
    "Create one single HTML file named index.html - a Minecraft-style voxel "
    "skyblock island rendered with Three.js loaded from a CDN. No build step, "
    "no bundler, no server, no external image files; everything except Three.js "
    "must be inside this one file.\\n\\n"
    "Use the provided Minecraft texture atlas (Pixel Perfection, CC BY-SA 4.0). "
    "It is embedded below as a base64 PNG data URI. Load it in JS with "
    "THREE.TextureLoader().load(ATLAS_URI) and set magFilter/minFilter to "
    "THREE.NearestFilter. Map cube faces to tiles with per-face UVs. Do NOT "
    "use flat colored cubes.\\n"
    "ATLAS_URI = \\"data:image/png;base64," + MINECRAFT_ATLAS_BASE64 + "\\"\\n\\n"
    "The scene must contain:\\n"
    "- A floating skyblock island of textured grass/dirt/stone blocks.\\n"
    "- A pond with a waterfall flowing off the edge.\\n"
    "- At least 2 trees (log + leaves blocks).\\n"
    "- A small cabin with walls, door and roof.\\n"
    "- A camera that always looks AT the island (camera.lookAt on center).\\n"
    "- Smooth rendering with requestAnimationFrame. No animated sky needed.\\n\\n"
    "Output ONLY the complete HTML in a markdown code fence starting with "
    "```html and ending with ```. Do not include any other text."
)


''' % b64
s = s[:start] + new_prompt + s[end:]
p.write_text(s, encoding='utf-8')
print('shortened prompt written')