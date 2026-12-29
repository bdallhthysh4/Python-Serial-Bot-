"""Self-contained split and verified reassembly for the Threnody iPhone build."""
import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile

LIMIT = 15_000_000
MANIFEST = "SHA256SUMS"
OUTPUT = "Threnody.ipa"


def check(value, message):
    if not value:
        raise ValueError(message)


def split(source, folder):
    source, folder = Path(source), Path(folder)
    check(source.is_file() and source.stat().st_size > 0, "Missing or empty IPA")
    folder.mkdir(exist_ok=False)
    whole = hashlib.sha256()
    entries = []
    with source.open("rb") as stream:
        while True:
            data = stream.read(LIMIT)
            if not data:
                break
            whole.update(data)
            name = f"part_{len(entries)+1:02d}"
            (folder / name).write_bytes(data)
            entries.append(f"{hashlib.sha256(data).hexdigest()}  {name}\n")
    entries.append(f"{whole.hexdigest()}  {OUTPUT}\n")
    (folder / MANIFEST).write_text("".join(entries), encoding="ascii")
    shutil.copyfile(__file__, folder / "parts.py")
    verify(folder)
    return len(entries) - 1


def verify(folder, destination=None):
    folder = Path(folder)
    entries = (folder / MANIFEST).read_text(encoding="ascii").splitlines()
    check(len(entries) >= 2, "Empty manifest")
    expected = [f"part_{n:02d}" for n in range(1, len(entries))]
    check({p.name for p in folder.glob("part_*")} == set(expected),
          "Missing or extra parts. Keep only the parts for one build together.")
    whole = hashlib.sha256()
    for n, name in enumerate(expected):
        part = folder / name
        size = part.stat().st_size
        check(0 < size <= LIMIT and (n == len(expected) - 1 or size == LIMIT),
              f"Wrong size for {name}")
        data = part.read_bytes()
        check(entries[n] == f"{hashlib.sha256(data).hexdigest()}  {name}",
              f"Invalid SHA-256 for {name}")
        whole.update(data)
        if destination is not None:
            destination.write(data)
    check(entries[-1] == f"{whole.hexdigest()}  {OUTPUT}", "Final SHA-256 does not match")
    return whole.hexdigest()


def join(folder):
    folder = Path(folder)
    result = folder / OUTPUT
    check(not result.exists(), f"{result} already exists")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        staged = Path(tmp) / OUTPUT
        with staged.open("xb") as out:
            digest = verify(folder, out)
        check(not result.exists(), "Output already exists")
        staged.rename(result)
    print(result, digest)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("command", choices=["join", "verify"], default="join", nargs="?")
    ap.add_argument("folder", type=Path, default=Path(__file__).resolve().parent, nargs="?")
    opts = ap.parse_args()
    try:
        if opts.command == "verify":
            print(verify(opts.folder))
        else:
            join(opts.folder)
    except (OSError, ValueError) as exc:
        ap.error(str(exc))
