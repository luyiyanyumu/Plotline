"""Build the offline browser catalog from a matching official Odoo source tree."""
import argparse
import ast
import json
from pathlib import Path


def browser_terms(path):
    terms = {}
    for entry in path.read_text(encoding="utf-8-sig").split("\n\n"):
        lines = entry.splitlines()
        if "#. odoo-javascript" not in lines or any(
            line.startswith("#,") and "fuzzy" in line for line in lines
        ):
            continue
        values = {}
        key = None
        for line in lines:
            if line.startswith(("msgid ", "msgstr ")):
                key, string = line.split(" ", 1)
                values[key] = ast.literal_eval(string)
            elif line.startswith('"') and key:
                values[key] += ast.literal_eval(line)
            else:
                key = None
        if values.get("msgid") and values.get("msgstr"):
            terms[values["msgid"]] = values["msgstr"]
    return terms


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--addons", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    catalogs = {}
    for module in ("base", "bus", "web", "html_editor", "mail"):
        source = args.addons / module / "i18n" / "zh_CN.po"
        if source.is_file():
            catalogs[module] = browser_terms(source)
    if not catalogs.get("web"):
        raise SystemExit("Missing official web browser translations")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(catalogs, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    args.output.write_text(
        "/*! Odoo Community zh_CN browser translations, Odoo S.A. and contributors. */\n"
        "window.PlotlineOdooChinese = " + payload + ";\n",
        encoding="utf-8", newline="\n",
    )


if __name__ == "__main__":
    main()
