"""Check that upstream and fork modules retain their correct source URLs."""

import ast
from pathlib import Path

root = Path(__file__).resolve().parents[1]
for path in sorted(root.glob("*/__manifest__.py")):
    manifest = ast.literal_eval(path.read_text(encoding="utf-8"))
    owner = (
        "yalnajjar2" if path.parent.name == "account_remittance_tracking" else "OCA"
    )
    expected = f"https://github.com/{owner}/bank-payment"
    if manifest.get("website") != expected:
        raise SystemExit(f"{path}: expected website {expected}")
