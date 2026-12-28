"""Write filaments.json: Bambu filament IDs (tray_info_idx, e.g. "GFS05") to
names ("Support For PLA/PETG"), taken from Bambu Studio's profiles. The
printer sends only the ID for external spools.

Usage: python make_filaments.py <out.json> [Bambu Studio profiles/BBL/filament dir]
"""

import json
import os
import sys

SRC = "/Applications/BambuStudio.app/Contents/Resources/profiles/BBL/filament"


def main():
    src = sys.argv[2] if len(sys.argv) > 2 else SRC
    names = {}
    for f in sorted(os.listdir(src)):
        if not f.endswith("@base.json"):
            continue
        with open(os.path.join(src, f)) as fh:
            d = json.load(fh)
        if d.get("filament_id"):
            name = d["name"].replace(" @base", "")
            for prefix in ("Bambu ", "Generic "):
                if name.startswith(prefix):
                    name = name[len(prefix) :]
            names[d["filament_id"]] = name
    with open(sys.argv[1], "w") as fh:
        json.dump(names, fh, sort_keys=True, separators=(",", ":"))
    print(len(names), "filaments")


if __name__ == "__main__":
    main()
