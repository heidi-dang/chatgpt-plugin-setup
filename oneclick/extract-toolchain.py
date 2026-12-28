import pathlib
import sys
import tarfile

def extract(archive, dest, allowed=None):
    with tarfile.open(archive, "r:*") as tf:
        members = tf.getmembers()
        if len(members) > 100000 or sum(m.size for m in members) > 1024**3:
            raise ValueError("archive exceeds limits")
        seen = set()
        for m in members:
            p = pathlib.PurePosixPath(m.name)
            if p.is_absolute() or ".." in p.parts or len(p.parts) < 1:
                raise ValueError("unsafe archive path")
            parts = p.parts[1:]
            if not parts:
                if not m.isdir():
                    raise ValueError("invalid archive root")
                continue
            if allowed is not None:
                if len(parts) != 1 or parts[0] not in allowed:
                    continue
                parts = ("bin", parts[0])
            target = dest.joinpath(*parts)
            if not target.parent.resolve().is_relative_to(dest.resolve()):
                raise ValueError("unsafe archive parent")
            if target in seen:
                raise ValueError("duplicate archive member")
            seen.add(target)
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as out, tf.extractfile(m) as src:
                    while chunk := src.read(1024*1024):
                        out.write(chunk)
                target.chmod(0o700 if m.mode & 0o111 else 0o600)
            elif m.issym() and allowed is None:
                # Only relative links contained in the extracted tree.
                link = pathlib.PurePosixPath(m.linkname)
                if link.is_absolute() or not (target.parent / link).resolve().is_relative_to(dest.resolve()):
                    raise ValueError("unsafe symlink")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.symlink_to(m.linkname)
            else:
                raise ValueError("unsupported archive member")

if __name__ == "__main__":
    dest = pathlib.Path(sys.argv[3])
    dest.mkdir(mode=0o700)
    extract(sys.argv[1], dest)
    extract(sys.argv[2], dest, {"uv", "uvx"})
