"""Makes the data of web/guard.html from a run of `brainmap.py guard`: python3 runner/guard_page.py MADE [OUT [FIRST]]

Every page tried is in it. Only some have their recordings, to keep the repository small: of each
way to end, a few whose picture tells most, and some that the guard did not save. FIRST is the page shown first."""
import json
import pathlib
import shutil
import sys

KEPT = {"picture": 10, "game": 10, "linux": 6, "machine": 3}
LOST = 5  # of those the guard was too late for
MOST = 700_000  # bytes of one recording


def main(made: pathlib.Path, out: pathlib.Path, first: int | None) -> None:
    found = json.loads((made / "guard.json").read_text())
    shutil.rmtree(out / "clips", ignore_errors=True)
    (out / "clips").mkdir(parents=True)
    size = lambda page, name: (made / "clips" / f"{page['block']}-{name}.gz").stat().st_size
    fits = [page for page in found["pages"] if page["without"] != "same" and size(page, "without") < MOST]
    fits.sort(key=lambda page: -size(page, "without"))  # the longer a recording differs, the more there is to see
    chosen = [page for kind, count in KEPT.items() for page in [one for one in fits if one["without"] == kind and one["with"] == "same" and one["after_us"] is not None][:count]]
    chosen += [page for page in fits if page["with"] != "same"][:LOST]
    blocks = {page["block"] for page in chosen}
    for page in chosen:
        for name in ("without", "with"):
            if page[name] != "same":
                shutil.copy(made / "clips" / f"{page['block']}-{name}.gz", out / "clips")
    shutil.copy(made / "clips" / "control.gz", out / "clips")
    pages = [{key: page[key] for key in ("block", "held", "without", "with", "after_us")} | ({"filmed": True} if page["block"] in blocks else {}) | ({"first": True} if page["block"] == first else {}) for page in found["pages"]]
    (out / "guard.json").write_text(json.dumps({"undamaged": found["undamaged"], "pages": pages}, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main(pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2] if len(sys.argv) > 2 else "web/guard"), int(sys.argv[3]) if len(sys.argv) > 3 else None)
