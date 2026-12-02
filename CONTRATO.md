# Contrato del motor de Larry's Hoard

Lo usan la interfaz (`relevo/web/static/`), el servidor MCP y los conectores. Todo es JSON UTF-8.
Servidor: `python -m relevo serve --data <carpeta local> --team <carpeta compartida> --as "<nombre>" --port 8840`.

## La ficha

```json
{
  "id": "ana-3",                    // estable, lo genera el motor; el ticket es un campo
  "rev": 5,                         // sube con cada guardado aceptado
  "record": { "title": "...", "owner": "Ana", "ticket": "DEMO-17", "repo": "demo-utils",
              "component": "Librería", "kind": "Desarrollo", "details": "", "integration": "",
              "branch": "feature/DEMO-17", "pr": "#9", "base": "develop", "ci": "En verde",
              "head": "abc218f", "tested": "abc218f", "evidence": "...", "promotion": "",
              "alert": "", "severity": "Por confirmar", "package": "", "affected": "", "fixed": "",
              "scan": "", "blocker": "", "handoff": "" },
  "sources": { "branch": {"origin": "observado", "by": "Ana", "ts": 1795172000},
               "pr":     {"origin": "declarado", "by": "Ana", "ts": 1795172100} },
  "field_rev": { "owner": 4, "evidence": 5 },
  "flow": { "status": "En curso", "action": "…", "target": "develop", "branchHint": "feature/DEMO-17",
            "steps": [ {"id": "ticket", "label": "Ticket Jira", "hint": "…", "done": true, "origin": "observado"} ] },
  "observed": { "git": {…}, "scan": {"summary": "…", "new": [..], "blocking": [..]}, "planning": {"row": 12, …} },
  "drift": [ {"id": "branch-missing", "text": "…", "field": "branch"} ],
  "steps": [ {"id": "ana:41", "kind": "planning.write", "mode": "file|manual|live", "title": "…",
              "preview": "…", "state": "pending|applied|failed|manual|discarded", "detail": "…"} ],
  "history": [ {"ts": 1795172000, "author": "Ana", "text": "Actualizó responsable (Ana → Bea)", "rev": 4} ],
  "notices": [ {"for": "Bea", "text": "Tu cambio de «Responsable» no entró: …", "field": "owner", "value": "…"} ]
}
```

Los campos y opciones de `record` salen del perfil (`GET /api/profile` → `fields`, `options`, `components`).
Un dato `observado` (lo leyó el motor de git, del informe o del Excel) manda sobre uno `declarado` (lo tecleó alguien); si no coinciden aparece en `drift`.

## Rutas

| Método y ruta | Cuerpo | Respuesta |
| --- | --- | --- |
| `GET /api/state?stamp=S` | | `{me, team, stamp, cards:[ficha], events:[…150], people:[…], sync:{…}}`; con `stamp` igual al actual responde `{unchanged:true, stamp}` |
| `GET /api/cards/<id>` | | ficha |
| `POST /api/cards` | `{record}` | `201` ficha. `400 {error}` si el perfil la rechaza |
| `POST /api/cards/<id>` | `{rev, record}` (la ficha entera, como la editó la persona) | ficha. **`409 {error, fields:[…], card}`** si otra persona cambió *los mismos campos* desde `rev`; cambios en campos distintos se fusionan solos. La interfaz conserva el borrador |
| `POST /api/cards/<id>/observe` | `{}` | ficha, tras leer git, informe y planning en este puesto |
| `POST /api/cards/<id>/plan` | `{}` | ficha con los pasos pendientes en `steps` (lo que hay que escribir fuera: fila del planning, comentario del ticket, texto de la PR) |
| `POST /api/steps/<id>/apply` · `/done` · `/discard` | `{}` | ficha. `apply` ejecuta (file/live); `done` marca hecho a mano |
| `POST /api/cards/<id>/handoff` | `{rev, to, note}` | ficha (cambia responsable y deja el paquete de relevo) |
| `GET /api/cards/<id>/texts` | | `{branch, commit, pr_title, pr_body, ticket_comment, handoff}` generados sin modelo |
| `GET /api/daily?person=P&hours=24` | | `{text, done:[…], next:[…], blocked:[…]}` |
| `GET /api/planning` | | `{path, sheet, rows:[{row, title, owner, ticket, state, reason, card}]}` de la persona actual |
| `POST /api/planning/import` | `{rows:[n,…]}` | `{created:[id,…]}` |
| `GET /api/profile` | | perfil activo (campos, opciones, componentes, patrones) |
| `GET /api/me` · `POST /api/me` | `{name, repos:{"demo-utils":"C:/…"}, planning:"C:/…xlsx"}` | configuración de este puesto (no se comparte) |
| `GET /api/sync/authors` · `GET /api/sync/events?author=A&after=N` · `POST /api/sync/events` | `{author, events}` | par HTTP: los mismos eventos que viajan por la carpeta |

## Cadena, conexiones y navegador

| Método y ruta | Cuerpo | Respuesta |
| --- | --- | --- |
| `POST /api/jornada` | `{command, engine, model}` | asignaciones del día, fichas y ramas creadas; el trabajo llega hasta la primera PR |
| `GET /api/cards/<id>/chain` · `POST …/chain` | `{action: "start"\|"stop", until: "paso"\|"pr"\|"final", confirm}` | `{running, station, log}`; `confirm` es la parada que la persona acaba de aceptar |
| `GET /api/cards/<id>/changes` · `POST …/changes` | selección por fragmento, fichero o lote | diff pendiente antes del commit; `409` si el árbol cambió |
| `GET /api/merges` · `POST /api/merges/review` | `{repo, number, approve}` | PR abiertas del equipo con checks y aprobaciones |
| `GET /api/engines` | | motores del perfil y cuáles están disponibles en este puesto |
| `GET /api/connect` | | `{git, repos, forge, jira, engines, browser, network}`: lo que el puesto tiene y lo que falta. Nunca devuelve credenciales |
| `POST /api/connect/scan` | `{root}` | `{found, linked, proposal}`; enlaza los checkouts por su remoto y propone la forja |
| `POST /api/connect/forge` | `{api, repos}` | guarda la forja en el `perfil.json` del equipo |
| `POST /api/connect/test` | `{what: "forge"\|"jira"\|"git"\|"engine"\|"browser"}` | `{ok, detail}`; solo lee |
| `GET /api/metrics?days=30` | | `{team, first_pass, automation, outside_writes, engine_minutes, human_minutes, people, weeks, waiting, failed, flaky}` calculado del registro |
| `POST /api/vulns/fetch` | `{repo}` | trae los avisos abiertos del servidor de análisis (`scans.sonar`) y los guarda en el puesto: `{repo, count}` |
| `GET /api/vulns` · `POST /api/vulns/open` | `{repo, keys:[…]}` | avisos de los informes agrupados por dependencia o regla; abre una historia de vulnerabilidad por grupo y devuelve `{created, skipped}` |
| `POST /api/connect/diagnostic` | `{}` | `{text}`: todas las comprobaciones, sin credenciales ni rutas personales |
| `GET /api/search?q=` | | `{items:[{kind, id, title, detail, open?}]}`; `kind` es `story`, `rule`, `document`, `setting` o `doc`. Un `setting` trae `open`: `{where: "station"\|"connect"\|"rules"\|"profile"\|"setup", field\|section\|key}` |
| `GET /api/guide/doc?id=` · `/api/guide/docs` · `/api/guide/setting?key=` | | sección de la documentación con sus hermanas; índice; valor actual de una clave del perfil y fichero donde se cambia |
| `POST /api/me` (credenciales) | `{tokens:{jira, jira_user, forge}, forget_tokens:[…]}` | van al almacén de credenciales del puesto; la respuesta solo dice cuáles hay (`has_tokens`) y dónde (`tokens_where`) |
| `POST /api/connect/vsix` · `/api/connect/browser-install` | `{}` | `{ok, detail}` |
| `POST /api/browser/open` | `{url}` | abre el navegador del puesto con ventana, para iniciar sesión |
| `POST /api/cards/<id>/capture` | `{url}` | ficha con la captura en `captures`; la imagen se sirve en `/evidence/<id>/<fichero>.png` |
| `POST /api/cards/<id>/recipe` | `{name, vars}` | `{steps, read, shots}` |

`forge.kind` en el perfil es `github` o `bitbucket` (REST 1.0, `PROYECTO/repositorio`); si falta, se deduce de `forge.api`. Los dos conectores ofrecen lo mismo: `find`, `open`, `get`, `list_open`, `checks`, `reviews`, `review`, `merge` y `whoami`.

Una edición de ficha lleva, por cada campo, el identificador de la última escritura que su autora tenía delante (`seen`). El conflicto se decide con eso y no con el número de revisión, que solo vale en el puesto que lo contó.

## Reglas (`relevo/rules`)

`ruta(record: dict, perfil: dict) -> {"status", "action", "target", "branchHint", "steps": [(id, label, hint, done)]}`.
Función pura, sin E/S. El motor la llama con el `record` efectivo (observado sobre declarado). Si el paquete `relevo.rules` no existe se usa `relevo.core.route`, que hace lo mismo leyendo el perfil.

## Perfil

`perfil.demo.json` (ficticio, versionado) y, en cada equipo, su perfil real **fuera del repo**. Claves: `fields`, `options`, `components` (por componente: `first_pr_base`, `merge_first`, `promotion`), `branch.pattern`, `ticket.pattern`, `planning` (hoja y columnas), `evidence_slots`, `scans`.

## Acceso por red

La UI personal se sirve en loopback. El listener compartido acepta dos capacidades independientes.

| Destinatario | Cabecera | Rutas admitidas |
| --- | --- | --- |
| Navegador con invitación `#join=` | `X-Relevo-Key` | `GET /api/state` devuelve `role: reader`, equipo y fichas con los campos visibles de mesa. Acepta `stamp`. |
| Puesto con invitación `#sync=` | `X-Relevo-Sync-Key` | `GET /api/sync/authors`, `GET /api/sync/events?author=…&after=…`, `POST /api/sync/events`. |

El puesto personal puede consultar `GET /api/sharing`, revelar la invitación de escritura con `POST /api/sharing/sync-invite`, vincularse con `POST /api/sharing/connect {"invitation":"…#sync=…"}` y desvincularse con `POST /api/sharing/disconnect`. El fragmento se extrae antes de las solicitudes HTTP. Un cliente de sincronización envía la clave únicamente al origen autorizado y no sigue redirecciones.
