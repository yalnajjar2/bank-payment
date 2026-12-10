#!/usr/bin/env python3
"""Static checks for release source files; not an Odoo runtime test."""

import ast
import csv
import logging
import pathlib
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[1]
modules = sorted(p.parent for p in ROOT.glob("*/__manifest__.py"))
assert modules, "No Odoo addons found"
for module in modules:
    manifest = ast.literal_eval(
        (module / "__manifest__.py").read_text(encoding="utf-8")
    )
    assert manifest["version"].startswith("19.0."), module.name
    for key in ("data", "demo"):
        for name in manifest.get(key, []):
            assert (module / name).is_file(), f"{module.name}: {name}"
    assert (module / "i18n/ar.po").is_file(), f"Arabic catalog missing: {module.name}"
    for source in module.rglob("*.py"):
        ast.parse(source.read_text(encoding="utf-8"), filename=str(source))
    for source in module.rglob("*.xml"):
        ET.parse(source)
    for source in module.glob("security/*.csv"):
        with source.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        if rows:
            assert all(len(row) == len(rows[0]) for row in rows), source
logging.basicConfig(level=logging.INFO)
logging.info("Static source checks passed: %s addons.", len(modules))
