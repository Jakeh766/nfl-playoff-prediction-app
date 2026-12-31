"""Refresh the static browser copy of the server's NFL divisions."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend" / "lambda"))

from league import NFL_DIVISIONS


def main():
    path = ROOT / "frontend" / "teams.js"
    source = path.read_text(encoding="utf-8")
    start = source.index("const DIVISION_TEAMS = ")
    end = source.index(";", start)
    lines = ["const DIVISION_TEAMS = {"]
    for conference, divisions in NFL_DIVISIONS.items():
        lines.append(f"  {conference}: {{")
        for division, teams in divisions.items():
            lines.append(f"    {division}: {json.dumps(teams)},")
        lines.append("  },")
    lines.append("}")
    path.write_text(source[:start] + "\n".join(lines) + source[end:], encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
