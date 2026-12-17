"""Check the complete local uv runtime set and bundled license notices."""
import argparse
from importlib.metadata import distribution
from pathlib import Path
import tomllib

ROOT = Path(__file__).resolve().parents[1]
APPROVED = {
    "flexcache": ("0.3", "BSD-3-Clause"),
    "flexparser": ("0.4", "BSD-3-Clause"),
    "pint": ("0.26.2", "BSD-3-Clause"),
    "platformdirs": ("4.15.1", "MIT"),
    "pypdf": ("7.4.0", "BSD-3-Clause"),
    "typing-extensions": ("4.16.0", "PSF-2.0"),
}


def validate(packages):
    expected = sorted((name, version) for name, (version, _) in APPROVED.items())
    actual = sorted((pkg["name"], pkg["version"]) for pkg in packages
                    if pkg["name"] != "engineering-review-lab")
    if actual != expected:
        raise ValueError(f"Review dependency licenses: {actual!r} != {expected!r}")
    if any(pkg["source"].get("registry") != "https://pypi.org/simple"
           for pkg in packages if pkg["name"] in APPROVED):
        raise ValueError("Review package origin")


def notices():
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf8"))
    validate(lock["package"])
    lines = ["# Third-party notices", "",
             "Python runtime packages installed separately from PyPI. "
             "These terms apply to their respective packages.", ""]
    for name, (version, license_id) in APPROVED.items():
        dist = distribution(name)
        if dist.version != version:
            raise ValueError(f"{name}: installed {dist.version}, expected {version}")
        files = [f for f in dist.files or [] if f.name == "LICENSE" and ".dist-info/" in str(f)]
        if len(files) != 1:
            raise ValueError(f"Review license files for {name}")
        body = dist.locate_file(files[0]).read_text(encoding="utf8")
        lines.extend([f"## [{name} {version}](https://pypi.org/project/{name}/{version}/) "
                      f"({license_id})", "", "~~~text",
                      "\n".join(line.rstrip() for line in body.strip().splitlines()), "~~~", ""])
    return "\n".join(lines)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true")
    target = ROOT / "THIRD_PARTY_NOTICES.md"
    expected = notices()
    if parser.parse_args().write:
        target.write_text(expected, encoding="utf8", newline="\n")
    if expected != target.read_text(encoding="utf8"):
        raise SystemExit("Third-party notices changed. Review before updating.")
    print(f"Verified {len(APPROVED)} runtime packages and their license texts.")
