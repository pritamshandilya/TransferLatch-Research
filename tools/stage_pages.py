"""Prepare only the recorded lab for review. Never deploy or enable Pages."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def stage():
    html = (ROOT / "security-lab.html").read_text(encoding="utf-8")
    data = json.JSONDecoder().raw_decode(html.split("const data=", 1)[1])[0]
    if (not data["profiles"] or any(set(v) != set(data["signals"]) for v in data["profiles"].values())
            or "connect-src 'none'" not in html or not data["traces"]
            or set(data["traces"]) != set(data["cases"])):
        raise ValueError("Expected a self-contained replay with every scenario")
    target = ROOT / "_site"
    target.mkdir(exist_ok=True)
    if target.is_symlink() or any(
        item.name not in {"index.html", ".nojekyll"} or item.is_symlink()
        or not item.is_file() for item in target.iterdir()
    ):
        raise ValueError("Use a clean _site directory reserved for the recorded lab")
    (target / "index.html").write_text(html, encoding="utf-8")
    (target / ".nojekyll").touch()


if __name__ == "__main__":
    stage()
