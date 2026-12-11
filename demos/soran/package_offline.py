from pathlib import Path
import base64

ROOT = Path(__file__).resolve().parent
D = ROOT / "dist"

h = (D / "index.html").read_text(encoding="utf-8")
h = h.replace(
    '<link rel="stylesheet" href="styles.css">',
    "<style>" + (D / "styles.css").read_text(encoding="utf-8") + "</style>",
)
h = h.replace('<script src="demo-data.js" defer></script>', "").replace(
    '<script src="app.js" defer></script>', ""
)
h = h.replace(
    "</body>",
    "<script>"
    + (D / "demo-data.js").read_text(encoding="utf-8")
    + "\n"
    + (D / "app.js").read_text(encoding="utf-8")
    + "</script></body>",
)
h = h.replace(
    'href="icon.svg"',
    'href="data:image/svg+xml;base64,'
    + base64.b64encode((D / "icon.svg").read_bytes()).decode()
    + '"',
)
(D / "offline.html").write_text(h, encoding="utf-8")
print("Offline HTML bundled:", len(h.encode("utf-8")), "bytes")
