"""Where this workstation keeps its tokens.

On Windows they go to the user's credential vault (the one behind «Administrador de credenciales»),
so they are encrypted with the user's sign-in and never sit in a readable file. Elsewhere, and for
the demo and the tests (``RELEVO_SECRETS=file``), they go to a file only its owner can read.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path


def _vault():
    import ctypes
    from ctypes import wintypes as w

    class CRED(ctypes.Structure):
        _fields_ = [("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR), ("Comment", w.LPWSTR),
                    ("LastWritten", w.FILETIME), ("CredentialBlobSize", w.DWORD), ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
                    ("Persist", w.DWORD), ("AttributeCount", w.DWORD), ("Attributes", ctypes.c_void_p),
                    ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR)]

    api = ctypes.WinDLL("advapi32", use_last_error=True)
    api.CredWriteW.argtypes = [ctypes.POINTER(CRED), w.DWORD]
    api.CredWriteW.restype = w.BOOL
    api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.POINTER(CRED))]
    api.CredReadW.restype = w.BOOL
    api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
    api.CredDeleteW.restype = w.BOOL
    api.CredFree.argtypes = [ctypes.c_void_p]
    return ctypes, CRED, api


class Secrets:
    GENERIC, LOCAL_MACHINE = 1, 2

    def __init__(self, data_dir, backend: str = ""):
        self.dir = Path(data_dir)
        self.backend = backend or os.environ.get("RELEVO_SECRETS") or ("vault" if sys.platform == "win32" else "file")
        # one set of entries per workstation folder, so two profiles on one PC do not share tokens
        self.scope = hashlib.sha256(str(self.dir.resolve()).casefold().encode("utf-8")).hexdigest()[:10]
        self.file = self.dir / "credenciales.json"
        self.where = "almacén de credenciales de Windows" if self.backend == "vault" else "fichero privado de este puesto"

    def _target(self, key: str) -> str:
        return f"Relevo/{self.scope}/{key}"

    def _file(self) -> dict:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        draft = self.file.with_name(self.file.name + ".nuevo")
        fd = os.open(str(draft), os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        os.replace(draft, self.file)

    def get(self, key: str) -> str:
        if self.backend != "vault":
            return str(self._file().get(key, ""))
        ctypes, CRED, api = _vault()
        ref = ctypes.POINTER(CRED)()
        if not api.CredReadW(self._target(key), self.GENERIC, 0, ctypes.byref(ref)):
            return ""
        try:
            return ctypes.string_at(ref.contents.CredentialBlob, ref.contents.CredentialBlobSize).decode("utf-16-le")
        finally:
            api.CredFree(ref)

    def set(self, key: str, value: str) -> None:
        if not value:
            return self.delete(key)
        if self.backend != "vault":
            return self._save({**self._file(), key: value})
        ctypes, CRED, api = _vault()
        blob = value.encode("utf-16-le")
        buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
        cred = CRED(Type=self.GENERIC, TargetName=self._target(key), CredentialBlobSize=len(blob),
                    CredentialBlob=ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)), Persist=self.LOCAL_MACHINE, UserName="relevo")
        if not api.CredWriteW(ctypes.byref(cred), 0):
            raise OSError(f"Windows no ha guardado la credencial (error {ctypes.get_last_error()}).")

    def delete(self, key: str) -> None:
        if self.backend != "vault":
            data = self._file()
            if data.pop(key, None) is not None:
                self._save(data)
            return
        _, _, api = _vault()
        api.CredDeleteW(self._target(key), self.GENERIC, 0)

    def all(self, keys) -> dict:
        return {k: v for k in keys if (v := self.get(k))}
