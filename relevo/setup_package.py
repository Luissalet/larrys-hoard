"""Construye el ZIP de fuentes a partir de su manifiesto, con metadatos estables."""
from __future__ import annotations

import argparse
import os
import tempfile
import zipfile
from pathlib import Path, PurePosixPath

MANIFEST = "relevo/portable-files.txt"


def build_zip(output_path, root=None) -> Path:
    root = Path(root or Path(__file__).resolve().parents[1]).resolve()
    output = Path(output_path).resolve()
    output.parent.mkdir(parents=True, exist_ok=True)
    names = {MANIFEST}
    for line in (root / MANIFEST).read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            names.add(line.strip())
    tmp = tempfile.NamedTemporaryFile(prefix=".relevo-", suffix=".zip", dir=output.parent, delete=False)
    tmp.close()
    try:
        with zipfile.ZipFile(tmp.name, "w") as bundle:
            for name in sorted(names):
                rel = PurePosixPath(name)
                path = (root / name).resolve()
                if rel.is_absolute() or ".." in rel.parts or not path.is_relative_to(root) or path == output:
                    raise ValueError("El manifiesto debe contener rutas relativas de producto.")
                info = zipfile.ZipInfo("larrys-hoard/" + rel.as_posix(), date_time=(2025, 1, 1, 0, 0, 0))
                info.create_system = 3
                info.external_attr = (0o100644 << 16)
                bundle.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)
        os.replace(tmp.name, output)
        return output
    finally:
        Path(tmp.name).unlink(missing_ok=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser(description="Empaquetar el código de Larry's Hoard")
    p.add_argument("output", nargs="?", default="dist/larrys-hoard-portable.zip")
    print(build_zip(p.parse_args().output))
