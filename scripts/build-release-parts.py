"""Split the Windows installers for GitHub Releases and build their offline restorer."""

import argparse
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path


NAME = re.compile(r"Plotline(-Rust)?-Setup-(\d+\.\d+\.\d+)-win-x64\.exe")
TEMPLATE = Path(__file__).with_name("restore-installers.cmd.in")
HELPER = "Restore-Plotline-Installers.cmd"
PART_SIZE = 256 * 1024 * 1024


def write_atomic(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    scratch = Path(temporary.name)
    try:
        with temporary:
            temporary.write(data)
        os.replace(scratch, path)
    finally:
        scratch.unlink(missing_ok=True)


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def matches(path, spec):
    return path.is_file() and path.stat().st_size == spec["size"] and digest(path) == spec["sha256"]


def manifest_path(out, filename):
    return out / ".release-parts" / (filename + ".json")


def split(source, out, part_bytes):
    name = source.name
    if not NAME.fullmatch(name) or not source.is_file():
        raise ValueError(f"Expected Plotline[-Rust]-Setup-X.Y.Z-win-x64.exe: {source}")
    if not 1 <= part_bytes <= PART_SIZE:
        raise ValueError(f"Part size must be between 1 and {PART_SIZE} bytes.")
    if not source.stat().st_size:
        raise ValueError("Cannot release an empty installer.")
    whole = hashlib.sha256()
    parts = []
    with source.open("rb") as inp:
        while data := inp.read(part_bytes):
            whole.update(data)
            part = {"name": f"{name}.part{len(parts) + 1:02d}", "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest()}
            destination = out / part["name"]
            if not matches(destination, part):
                write_atomic(destination, data)
            parts.append(part)
            print(part["name"], part["sha256"], flush=True)
    spec = {"name": name, "size": sum(p["size"] for p in parts),
            "sha256": whole.hexdigest(), "parts": parts}
    write_atomic(manifest_path(out, name), json.dumps(spec, indent=2).encode("ascii"))
    print(f"Complete {name}: {spec['sha256']}", flush=True)


def finalize(version, out):
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("Expected a three-part release version.")
    editions = []
    sums = []
    for product in ("Plotline", "Plotline-Rust"):
        name = f"{product}-Setup-{version}-win-x64.exe"
        spec = json.loads(manifest_path(out, name).read_text(encoding="ascii"))
        if spec["name"] != name or not spec["parts"]:
            raise ValueError(f"Invalid manifest for {name}")
        whole = hashlib.sha256()
        total = 0
        for index, part in enumerate(spec["parts"], start=1):
            part_name = f"{name}.part{index:02d}"
            if part["name"] != part_name:
                raise ValueError(f"Unexpected part name in {name}")
            individual = hashlib.sha256()
            size = 0
            with (out / part_name).open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    whole.update(chunk)
                    individual.update(chunk)
                    size += len(chunk)
            if size != part["size"] or individual.hexdigest() != part["sha256"]:
                raise ValueError(f"Part verification failed: {part_name}")
            sums.append(f"{part['sha256']}  {part_name}")
            total += size
        if total != spec["size"] or whole.hexdigest() != spec["sha256"]:
            raise ValueError(f"Whole installer verification failed: {name}")
        sums.append(f"{spec['sha256']}  {name}")
        editions.append(spec)
    template = TEMPLATE.read_text(encoding="ascii")
    manifest = json.dumps({"version": version, "editions": editions}, separators=(",", ":"))
    if template.count("@@MANIFEST@@") != 1:
        raise ValueError("The restoration template needs one manifest marker.")
    helper = template.replace("@@MANIFEST@@", manifest).replace("\n", "\r\n").encode("ascii")
    write_atomic(out / HELPER, helper)
    sums.append(f"{hashlib.sha256(helper).hexdigest()}  {HELPER}")
    write_atomic(out / "SHA256SUMS.txt", ("\n".join(sums) + "\n").encode("ascii"))
    print(f"Verified both editions. Prepared {out / HELPER} and SHA256SUMS.txt.", flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    part = commands.add_parser("split", help="Split a single complete installer.")
    part.add_argument("installer", type=Path)
    part.add_argument("--out", type=Path, required=True)
    part.add_argument("--part-bytes", type=int, default=PART_SIZE)
    finish = commands.add_parser("finalize", help="Verify both editions and write the helper and checksums.")
    finish.add_argument("--version", required=True)
    finish.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    if args.action == "split":
        split(args.installer, args.out, args.part_bytes)
    else:
        finalize(args.version, args.out)


if __name__ == "__main__":
    main()
