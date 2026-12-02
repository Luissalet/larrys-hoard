"""Read an .xlsx and change single cells in place.

The workbook is never rebuilt: only the XML of the touched sheet is edited and
every other part of the file is copied byte for byte, so styles, validations,
pivot tables, charts and macros stay as they were. Text is written as inline
strings, which avoids touching the shared string table.
"""
from __future__ import annotations

import datetime as _dt
from contextlib import contextmanager
import os
import threading
import time
import re
import shutil
import tempfile
import zipfile
from html import escape, unescape
from pathlib import Path
from xml.etree import ElementTree as ET

NS = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main",
      "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
      "p": "http://schemas.openxmlformats.org/package/2006/relationships"}


class ExcelError(Exception):
    pass


class ExcelLocked(ExcelError):
    """The file is open in Excel (here or by someone else)."""


def col_to_num(col: str) -> int:
    n = 0
    for ch in col.upper():
        n = n * 26 + (ord(ch) - 64)
    return n


def num_to_col(n: int) -> str:
    s = ""
    while n:
        n, rem = divmod(n - 1, 26)
        s = chr(65 + rem) + s
    return s


def split_ref(ref: str) -> tuple[str, int]:
    m = re.fullmatch(r"([A-Za-z]+)(\d+)", ref)
    if not m:
        raise ExcelError(f"Referencia de celda no válida: {ref}")
    return m.group(1).upper(), int(m.group(2))


def locked_by(path) -> str | None:
    """Name stored in Excel's owner file (``~$name.xlsx``) when the book is open."""
    p = Path(path)
    lock = p.with_name("~$" + p.name)
    if not lock.exists():
        return None
    try:
        raw = lock.read_bytes()
        n = raw[0]
        name = raw[1:1 + n].decode("latin-1", "replace").strip()
        return name or "otra persona"
    except (OSError, IndexError):
        return "otra persona"


def _sheet_paths(z: zipfile.ZipFile) -> dict[str, str]:
    wb = ET.fromstring(z.read("xl/workbook.xml"))
    rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
    targets = {r.get("Id"): r.get("Target") for r in rels.findall("p:Relationship", NS)}
    out = {}
    for s in wb.findall("m:sheets/m:sheet", NS):
        t = targets.get(s.get(f"{{{NS['r']}}}id"), "")
        t = t.lstrip("/")
        out[s.get("name")] = t if t.startswith("xl/") else "xl/" + t
    return out


def _shared(z: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in z.namelist():
        return []
    root = ET.fromstring(z.read("xl/sharedStrings.xml"))
    return ["".join(t.text or "" for t in si.iter(f"{{{NS['m']}}}t")) for si in root.findall("m:si", NS)]


def _read_archive(path):
    if os.name != "nt" or not isinstance(path, (str, os.PathLike)):
        return zipfile.ZipFile(path)
    # MoveFileEx cannot replace an open destination on Windows. Release the live
    # book before inflating XML or preparing an update, keeping large copies on disk.
    fp = tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024)
    try:
        with open(path, "rb") as book:
            shutil.copyfileobj(book, fp, length=256 * 1024)
        fp.seek(0)
        archive = zipfile.ZipFile(fp)
    except BaseException:
        fp.close()
        raise

    @contextmanager
    def reading():
        with fp, archive:
            yield archive
    return reading()


def sheet_names(path) -> list[str]:
    with _read_archive(path) as z:
        return list(_sheet_paths(z))


def read_sheet(path, sheet: str = "") -> dict:
    """Returns {"sheet": name, "cells": {"A1": value}, "formulas": {"C3"}, "max_row": n, "max_col": n}."""
    try:
        archive = _read_archive(path)
    except FileNotFoundError:
        raise ExcelError(f"No existe el fichero: {path}")
    except (zipfile.BadZipFile, PermissionError) as e:
        raise ExcelError(f"No se puede leer el Excel: {e}")
    with archive as z:
        paths = _sheet_paths(z)
        name = sheet or next(iter(paths), "")
        if name not in paths:
            raise ExcelError(f"No existe la hoja «{name}». Hojas: {', '.join(paths)}")
        date_props = ET.fromstring(z.read('xl/workbook.xml')).find('m:workbookPr', NS)
        date1904 = date_props is not None and date_props.get('date1904', '').lower() in ('true', '1')
        shared = _shared(z)
        root = ET.fromstring(z.read(paths[name]))
    cells, formulas, max_row, max_col = {}, set(), 0, 0
    m = f"{{{NS['m']}}}"
    for c in root.iter(f"{m}c"):
        ref = c.get("r")
        if not ref:
            continue
        t = c.get("t")
        v = c.find(f"{m}v")
        if c.find(f"{m}f") is not None:
            formulas.add(ref)
        if t == "inlineStr":
            val = "".join(x.text or "" for x in c.iter(f"{m}t"))
        elif v is None or v.text is None:
            continue
        elif t == "s":
            val = shared[int(v.text)] if int(v.text) < len(shared) else ""
        elif t in ("str", "e"):
            val = v.text
        elif t == "b":
            val = v.text == "1"
        else:
            try:
                f = float(v.text)
                val = int(f) if f.is_integer() else f
            except ValueError:
                val = v.text
        cells[ref] = val
        col, row = split_ref(ref)
        max_row = max(max_row, row)
        max_col = max(max_col, col_to_num(col))
    return {"sheet": name, "cells": cells, "formulas": formulas, "max_row": max_row, "max_col": max_col, "date1904": date1904}


def table(path, sheet: str = "", header_row: int = 1) -> dict:
    """The sheet as rows keyed by header text. Each row also carries ``_row``."""
    data = read_sheet(path, sheet)
    headers = {}
    for c in range(1, data["max_col"] + 1):
        v = data["cells"].get(f"{num_to_col(c)}{header_row}")
        if v not in (None, ""):
            headers[str(v).strip()] = num_to_col(c)
    rows = []
    for r in range(header_row + 1, data["max_row"] + 1):
        row = {h: data["cells"].get(f"{col}{r}", "") for h, col in headers.items()}
        letters = {num_to_col(c): data["cells"].get(f"{num_to_col(c)}{r}", "") for c in range(1, data["max_col"] + 1)}
        if any(v not in ("", None) for v in letters.values()):
            row["_row"] = r
            row["_cells"] = letters
            rows.append(row)
    return {"sheet": data["sheet"], "headers": headers, "rows": rows, "formulas": data["formulas"], "date1904": data["date1904"]}


def excel_serial(d: _dt.date) -> int:
    return (d - _dt.date(1899, 12, 30)).days


def _cell_xml(ref: str, value, style: str | None) -> str:
    s = f' s="{style}"' if style else ""
    if value is None or value == "":
        return f'<c r="{ref}"{s}/>'
    if isinstance(value, bool):
        return f'<c r="{ref}"{s} t="b"><v>{int(value)}</v></c>'
    if isinstance(value, (int, float)):
        return f'<c r="{ref}"{s}><v>{value}</v></c>'
    text = escape(str(value), quote=False)
    return f'<c r="{ref}"{s} t="inlineStr"><is><t xml:space="preserve">{text}</t></is></c>'


_ROW = r'<row\b[^>]*\br="{n}"[^>]*?(?:/>|>.*?</row>)'
_CELL = r'<c\b[^>]*\br="{ref}"[^>]*?(?:/>|>.*?</c>)'


def _patch_sheet_xml(xml: str, changes: dict) -> str:
    for ref, value in changes.items():
        col, rown = split_ref(ref)
        row_m = re.search(_ROW.format(n=rown), xml, re.S)
        if row_m:
            row_xml = row_m.group(0)
            cell_m = re.search(_CELL.format(ref=ref), row_xml, re.S)
            if cell_m:
                old = cell_m.group(0)
                if re.search(r"<f[\s>/]", old):
                    raise ExcelError(f"La celda {ref} tiene una fórmula y no se sobrescribe.")
                sm = re.search(r'\bs="(\d+)"', old[: old.index(">")] )
                new_row = row_xml[: cell_m.start()] + _cell_xml(ref, value, sm.group(1) if sm else None) + row_xml[cell_m.end():]
            else:
                new_cell = _cell_xml(ref, value, None)
                if row_xml.endswith("/>") and "</row>" not in row_xml:
                    new_row = row_xml[:-2] + ">" + new_cell + "</row>"
                else:
                    target = col_to_num(col)
                    pos = row_xml.rindex("</row>")
                    for cm in re.finditer(r'<c\b[^>]*\br="([A-Z]+)\d+"', row_xml):
                        if col_to_num(cm.group(1)) > target:
                            pos = cm.start()
                            break
                    new_row = row_xml[:pos] + new_cell + row_xml[pos:]
            xml = xml[: row_m.start()] + new_row + xml[row_m.end():]
        else:
            new_row = f'<row r="{rown}">{_cell_xml(ref, value, None)}</row>'
            if re.search(r"<sheetData\s*/>", xml):
                xml = re.sub(r"<sheetData\s*/>", "<sheetData>" + new_row + "</sheetData>", xml, count=1)
            else:
                pos = xml.index("</sheetData>")
                for rm in re.finditer(r'<row\b[^>]*\br="(\d+)"', xml):
                    if int(rm.group(1)) > rown:
                        pos = rm.start()
                        break
                xml = xml[:pos] + new_row + xml[pos:]
    return xml


_AFTER_CALCPR = ("oleSize", "customWorkbookViews", "pivotCaches", "smartTagPr", "smartTagTypes",
                 "webPublishing", "fileRecoveryPr", "webPublishObjects", "extLst")


def _force_recalc(xml: str) -> str:
    """Ask Excel to recalculate on open, so formulas that read a patched cell are not stale."""
    m = re.search(r"<calcPr\b[^>]*?/?>", xml)
    if m:
        tag = m.group(0)
        if "fullCalcOnLoad" in tag:
            return xml
        new = tag[:-2].rstrip() + ' fullCalcOnLoad="1"/>' if tag.endswith("/>") else tag[:-1] + ' fullCalcOnLoad="1">'
        return xml[: m.start()] + new + xml[m.end():]
    pos = xml.rindex("</workbook>")
    for name in _AFTER_CALCPR:
        f = re.search(rf"<{name}\b", xml)
        if f:
            pos = min(pos, f.start())
    return xml[:pos] + '<calcPr fullCalcOnLoad="1"/>' + xml[pos:]


def _signature(path) -> tuple:
    st = os.stat(path)
    return (st.st_mtime_ns, st.st_size)


def patch_cells(path, sheet: str, changes: dict, turn: "exclusive | None" = None) -> dict:
    """Write ``{"C5": value}`` into the sheet. Atomic: the file is replaced only when complete.

    With ``turn`` (see ``exclusive``) the replacement happens only while the turn is still ours and
    the book is the one that was read: a writer that lost its turn never overwrites a newer book.
    """
    path = Path(path)
    who = locked_by(path)
    if who:
        raise ExcelLocked(f"El Excel está abierto por {who}. Se reintenta cuando lo cierre.")
    if not changes:
        return {"written": 0}
    if turn is None:
        with exclusive(path) as owned:
            return patch_cells(path, sheet, changes, turn=owned)
    if path.resolve() != turn.path:
        raise ExcelError("El turno de escritura pertenece a otro planning.")
    try:
        before = _signature(path)
        archive = _read_archive(path)
    except FileNotFoundError:
        raise ExcelError(f"No existe el fichero: {path}")
    except PermissionError:
        raise ExcelLocked("El Excel está en uso por otro programa.")
    fd, tmp = tempfile.mkstemp(suffix=".xlsx", dir=str(path.parent))
    os.close(fd)
    try:
        with archive as zin:
            paths = _sheet_paths(zin)
            name = sheet or next(iter(paths), "")
            if name not in paths:
                raise ExcelError(f"No existe la hoja «{name}».")
            target = paths[name]
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zout:
                for item in zin.infolist():
                    data = zin.read(item.filename)
                    if item.filename == target:
                        data = _patch_sheet_xml(data.decode("utf-8"), changes).encode("utf-8")
                    elif item.filename == "xl/workbook.xml":
                        data = _force_recalc(data.decode("utf-8")).encode("utf-8")
                    zout.writestr(item, data, compress_type=item.compress_type)
        turn.publish(tmp, before)
    finally:
        if os.path.exists(tmp):
            try:
                os.remove(tmp)
            except OSError:
                pass
    return {"written": len(changes), "sheet": name}


STALE = 45.0   # a marker nobody has refreshed for this long belongs to a process that died or went to sleep
BEAT = 5.0     # how often a live holder refreshes its marker


class exclusive:
    """One writer at a time across workstations: a marker file beside the workbook, created atomically.

    Whoever holds it reads, checks and replaces the book; the others wait a few seconds and then say
    who is writing. The marker carries a token of its holder and is refreshed while the holder is
    alive, so a slow write keeps its turn. A holder that stopped (crash, suspended laptop) loses it
    after ``STALE`` seconds. A short kernel lock serializes ownership changes with the final
    validation and file replacement, leaving the archive transformation outside the lock.
    """

    def __init__(self, path, who: str = "", wait: float = 8.0, stale: float | None = None, beat: float | None = None):
        p = self.path = Path(path).resolve()
        self.marker = p.with_name(p.name + ".relevo-escribiendo")
        self.who, self.wait, self.held = who, wait, False
        self.stale = STALE if stale is None else stale
        self.beat = BEAT if beat is None else beat
        self.token = f"{who}|{os.getpid()}|{time.time_ns()}|{os.urandom(4).hex()}"
        self._stop = threading.Event()

    @contextmanager
    def _guard(self, deadline=None):
        from ..core.recovery import Busy, CardLock
        deadline = time.monotonic() + self.wait if deadline is None else deadline
        while True:
            try:
                lock = CardLock(self.path.parent, "xlsx:" + self.path.name.casefold())
                break
            except Busy:
                if time.monotonic() >= deadline:
                    raise ExcelLocked("Otro puesto está publicando el planning. Vuelve a intentarlo.")
                time.sleep(.025)
            except OSError as exc:
                raise ExcelError(f"No se pudo bloquear el planning para escribir: {exc}") from exc
        with lock:
            yield

    def publish(self, temporary, before):
        with self._guard():
            self.check()
            if _signature(self.path) != before:
                raise ExcelLocked("El planning cambió mientras se preparaba la escritura. Vuelve a aplicar el paso.")
            if locked_by(self.path):
                raise ExcelLocked("El Excel está abierto en otro programa. Se reintenta cuando se cierre.")
            try:
                os.replace(temporary, self.path)
            except PermissionError:
                raise ExcelLocked("El Excel está abierto en otro programa. Se reintenta cuando se cierre.")

    def _read(self) -> str:
        try:
            return self.marker.read_text(encoding="utf-8")
        except OSError:
            return ""

    def mine(self) -> bool:
        return self.held and self._read() == self.token

    def check(self) -> None:
        if not self.mine():
            raise ExcelLocked("Este puesto perdió su turno para escribir en el planning (estuvo parado demasiado tiempo). "
                              "No se ha escrito nada; vuelve a aplicar el paso.")

    def _keep_alive(self) -> None:
        while not self._stop.wait(self.beat):
            try:
                with self._guard():
                    if not self.mine():
                        return
                    os.utime(self.marker, None)
            except ExcelLocked:
                continue
            except (OSError, ExcelError):
                return

    def __enter__(self):
        limit = time.monotonic() + self.wait
        while True:
            with self._guard(limit):
                try:
                    if time.time() - self.marker.stat().st_mtime > self.stale:
                        self.marker.unlink()
                except FileNotFoundError:
                    pass
                try:
                    with self.marker.open("x", encoding="utf-8") as fh:
                        fh.write(self.token)
                except FileExistsError:
                    if time.monotonic() >= limit:
                        holder = self._read().split("|")[0]
                        raise ExcelLocked(f"{holder or 'Otro puesto'} está escribiendo en el planning ahora mismo. Se reintenta en un momento.")
                except OSError as e:
                    raise ExcelError(f"No se puede escribir junto al planning: {e}") from e
                else:
                    self.held = True
                    threading.Thread(target=self._keep_alive, daemon=True).start()
                    return self
            time.sleep(.05)

    def __exit__(self, *exc):
        self._stop.set()
        try:
            with self._guard():
                if self.mine():
                    self.marker.unlink()
        except (OSError, ExcelError):
            pass  # The marker will expire. Never remove one without holding the guard.
        finally:
            self.held = False
        return False


# -- a tiny writer, used only to build demo and test workbooks ---------------
def write_simple(path, sheet: str, rows: list[list]) -> None:
    def cell(r, c, v):
        return _cell_xml(f"{num_to_col(c)}{r}", v, "1" if r == 1 else None)
    body = "".join(f'<row r="{r}">' + "".join(cell(r, c, v) for c, v in enumerate(row, 1) if v not in (None, "")) + "</row>"
                   for r, row in enumerate(rows, 1))
    main = NS["m"]
    files = {
        "[Content_Types].xml": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/><Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/><Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml"/></Types>',
        "_rels/.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>',
        "xl/workbook.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><workbook xmlns="{main}" xmlns:r="{NS["r"]}"><sheets><sheet name="{escape(sheet)}" sheetId="1" r:id="rId1"/></sheets></workbook>',
        "xl/_rels/workbook.xml.rels": '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/><Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>',
        "xl/styles.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><styleSheet xmlns="{main}"><fonts count="2"><font><sz val="11"/><name val="Calibri"/></font><font><b/><sz val="11"/><name val="Calibri"/></font></fonts><fills count="2"><fill><patternFill patternType="none"/></fill><fill><patternFill patternType="gray125"/></fill></fills><borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders><cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs><cellXfs count="2"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/><xf numFmtId="0" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1"/></cellXfs></styleSheet>',
        "xl/worksheets/sheet1.xml": f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><worksheet xmlns="{main}"><cols><col min="1" max="8" width="24" customWidth="1"/></cols><sheetData>{body}</sheetData></worksheet>',
    }
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in files.items():
            z.writestr(name, text)
