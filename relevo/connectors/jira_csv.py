"""Buscar una historia concreta en una exportación local de Jira."""
import csv
import io
import re
import unicodedata


def folded(s):
    return "".join(c for c in unicodedata.normalize("NFKD",s.casefold().strip()) if not unicodedata.combining(c))


def records(data, pattern=r"[A-Z][A-Z0-9_]+-[1-9][0-9]*"):
    if not isinstance(data,str) or len(data)>2_000_000:
        raise ValueError("Selecciona un CSV de Jira de hasta 2 MB.")
    source=io.StringIO(data.lstrip("\ufeff"),newline="")
    try:
        dialect=csv.Sniffer().sniff(data[:8192],delimiters=",;\t")
    except csv.Error:
        dialect=csv.excel_tab if "\t" in data.partition("\n")[0] else csv.excel
    rows=csv.DictReader(source,dialect=dialect)
    headers={folded(h):h for h in rows.fieldnames or []}
    def column(*names):
        return next((headers[n] for n in names if n in headers),None)
    id_col=column("issue key","key","clave de incidencia","clave de la incidencia","clave")
    title_col=column("summary","resumen")
    state_col=column("status","estado")
    owner_col=column("assignee","persona asignada","asignado a","responsable")
    account_col=column("assignee id","assignee account id","assignee accountid","id de la persona asignada","id del responsable")
    assigned_col=column("assigned on","assignment date","fecha de asignacion")
    by_col=column("assigned by","asignado por","asignada por")
    if not id_col or not title_col:
        raise ValueError("Faltan las columnas Issue key / Clave y Summary / Resumen.")
    result=[]
    for row in rows:
        key=(row.get(id_col) or "").strip().upper()
        summary=(row.get(title_col) or "").strip()
        if not re.fullmatch(pattern,key):
            continue
        item = dict(ticket=key,title=summary,owner=(row.get(owner_col) or "").strip(),status=(row.get(state_col) or "").strip())
        account = (row.get(account_col) or "").strip()
        if account:
            item["assignee"] = {"accountId": account}
        if assigned_col:
            item["assigned_on"] = (row.get(assigned_col) or "").strip()
        if by_col:
            item["assigned_by"] = (row.get(by_col) or "").strip()
        result.append(item)
    return result

def matches(data, ticket, title, pattern=r"[A-Z][A-Z0-9_]+-[1-9][0-9]*"):
    return [r for r in records(data, pattern)
            if (r["ticket"] == ticket.upper().strip() if ticket else folded(title) == folded(r["title"]))]
