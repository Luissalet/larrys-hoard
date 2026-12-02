# Larry's Hoard

Larry's Hoard reúne tus historias de Jira, el planning y el trabajo de desarrollo en un solo puesto. En **Mi jornada** puedes pedirle que busque tus encargos, cruce Jira con el planning, prepare las ramas y empiece a trabajar. Cada historia tiene su propio worktree Git y conserva la evidencia de lo que ha hecho el motor. El equipo revisa el diff antes del commit y puede seguir los checks, aprobaciones y promociones.

**Primera prueba:** abre **Probar la demo.cmd** y pulsa **Enviar encargo**. La demo ejecuta Git y pruebas reales con una forja local, Jira de muestra y un motor determinista. Para utilizar la cuenta del editor, el VSIX conecta Larry's Hoard a GitHub Copilot y presenta los modelos que esa cuenta ofrece. Los conectores reales necesitan acceso a los servicios configurados por el equipo. [Recorrido, conexión y referencias](relevo/copilot/PROBAR.md)

## Usarlo desde un clon de GitHub

En Windows necesitas Git y Python 3.10 o posterior. En GitHub, abre **Code → HTTPS**, copia la URL y úsala con `git clone`. Entra en la carpeta `larrys-hoard`.

Abre **Probar la demo.cmd** para probar con datos ficticios o **Configurar este puesto.cmd** para configurar tus propias rutas. Elige una carpeta de equipo fuera del clon para las historias y el planning. El puesto personal se guarda por defecto en `%LOCALAPPDATA%\Relevo\puesto`.

Para actualizar, cierra el servidor con **Ctrl+C**, ejecuta `git pull --ff-only` dentro del clon y vuelve a abrir **Abrir Larry's Hoard.cmd**.

## Mis plantillas

Desde **Mis plantillas**, asigna un nombre a tu flujo, indica la rama de partida, los destinos de las PR de cada componente y las columnas de tu hoja de planificación. Pulsa **Guardar plantilla** y después **Usar en este puesto**. La selección se recuerda para esa carpeta de equipo. **Volver al perfil del equipo** recupera sus reglas originales.

La biblioteca se guarda en `plantillas.sqlite3`, en la carpeta de datos del puesto. Con la ubicación predeterminada queda fuera del clon y se conserva al actualizar la aplicación.

## Qué hace

Las decisiones sobre selección de encargos, revisión del diff, contexto y recuperación tienen ejemplos y fuentes en [Referencias de diseño](REFERENCIAS.md). También puedes buscar Backstage, Aider o Symphony con **Ctrl K**.

- **Documentación del equipo.** Guarda notas y enlaces en Biblioteca. Vincula una guía a un repositorio o ficha para encontrarla en la pestaña Guías. Ctrl+K busca en el contenido guardado, las reglas y las historias. Puedes autorizar que el motor reciba extractos de guías concretas.
- **Reglas editables.** Define instrucciones, intentos de corrección, revisión, paradas y aprobaciones para el equipo o para un repositorio. La vista previa muestra qué recibirá el motor en el próximo turno.
- **Alta en Windows.** Extrae el ZIP y abre **Configurar este puesto.cmd** para elegir tus rutas y comprobarlas. Un equipo nuevo puede crear su perfil desde el asistente, configurar Jira, identificar columnas de Excel y asociar encargos a repositorios con palabras clave. [Primeros pasos](PRIMEROS-PASOS.md)

- **Una ficha por historia** con su ruta: qué pasos tiene según el tipo de componente, cuáles están hechos y cuál es el siguiente.
- **Lee en vez de preguntar.** Con el repositorio enlazado en el puesto, la rama, los commits, si la rama de integración está incorporada, la versión y el changelog se leen de git. Lo leído manda sobre lo tecleado y cada dato dice de dónde sale.
- **Avisa de lo que no cuadra** entre git, la ficha, el planning y la exportación de Jira: rama que no existe, PR con la base equivocada, checks comprobados en un commit viejo, ID que falta en el planning, ticket en un estado que no corresponde.
- **Análisis de seguridad como diferencia.** Lee informes SARIF, `npm audit`, `pip-audit` y JSON genérico, y muestra solo lo que introduce la rama frente a la base. Detecta credenciales en claro en las líneas añadidas. Los hallazgos altos o críticos nuevos bloquean la ficha.
- **Planning en Excel.** Abre fichas desde las filas que llevan tu nombre y escribe el ID del ticket en su celda sin tocar nada más del libro. Si el libro está abierto, dice por quién y espera. Dos puestos que escriben a la vez se turnan y ninguno pisa al otro; un puesto que se quedó parado a media escritura pierde el turno y ya no puede reemplazar el libro. Si el planning es una hoja en línea, trabaja con una exportación y el ID se pega a mano.
- **Bandeja de pendientes.** «Poner al día» calcula lo que hay que escribir fuera (planning, rama, PR, ticket). Lo que Larry's Hoard puede hacer lo hace con un botón; lo demás queda como texto listo para copiar.
- **Textos sin modelo:** nombre de rama, mensaje de commit, título y cuerpo de la PR, comentario del ticket, paquete de relevo y daily.
- **Trabajo en equipo.** Todos ven la misma mesa. Dos personas pueden editar la misma ficha: los cambios en campos distintos se combinan y, si coinciden en un campo, quien llega después elige sin perder su borrador.
- **Para agentes.** El servidor MCP da acceso a las historias, los textos de entrega y la daily. `relevo_buscar` y `relevo_documento` permiten localizar una guía y leerla por fragmentos.

## La cadena

Cada historia recorre estaciones: ticket, rama, trabajo del motor, revisión del diff, commit, comprobaciones (pruebas, análisis y reglas de versión, con vueltas de arreglo si fallan), subida, pull request, revisión automática, checks de la forja, puesta al día con la base, fusión, promoción por las ramas del componente y cierre del ticket.

- **Decide por hechos.** La siguiente estación sale de lo que dicen git y la forja. Reanudar una historia a medias no repite commits ni abre una segunda PR.
- **Paradas.** El equipo elige dónde se detiene a pedir confirmación (por defecto, antes de fusionar). Se puede avanzar un paso, hasta la PR o hasta el final.
- **Revisión de cambios.** Antes del commit se ve el diff y se conserva o descarta por fragmento, por fichero o entero.
- **Fusiones.** Una vista con las PR abiertas del equipo, sus checks y aprobaciones.
- **Prueba de trabajo.** El cuerpo de la PR lleva lo que la respalda, sacado de lo observado: comprobaciones superadas y en qué commit, vueltas de arreglo, análisis frente a la base, quién revisó el diff y qué motor propuso los cambios. Se desactiva con `pr.proof` en el perfil.
- **Pruebas inestables.** Una comprobación que falla y pasa al repetirla en el mismo commit no gasta una vuelta de arreglo: se anota como inestable y aparece en Métricas. Se desactiva con `chain.retry_flaky`.
- **Motores.** El modelo que hace el trabajo es configuración: la extensión para VS Code que usa los modelos de la cuenta del editor, un asistente de línea de comandos, un agente por protocolo ACP o el motor de la demo. Se elige en **Este puesto**.

## Conexiones

**Conexiones** mira lo que el puesto ya tiene y pide solo lo que falta. Nada de ello sale del ordenador.

- **Repositorios.** Se indica la carpeta de los checkouts y Larry's Hoard los enlaza por su remoto. De los remotos deduce la dirección de la forja y la guarda en el perfil del equipo.
- **Dos forjas.** Habla con la API de GitHub (y GitHub Enterprise) y con la de Bitbucket Server o Data Center (`PROYECTO/repositorio`, estados de build como checks). El tipo se deduce del remoto: un clon con `/scm/` es de la segunda.
- **Forja.** Usa la credencial que el puesto ya tiene (la de `gh` o la del almacén de credenciales de git), sin abrir ventanas y sin guardarla. Si no hay ninguna, enlaza a la página donde se crea el token.
- **Jira.** Con token personal, por API. Sin token, con una exportación CSV o con el navegador. «Probar» avisa de los campos que ese Jira exige al crear un ticket y el perfil no rellena; se añaden en `jira.create_fields`.
- **Credenciales.** Los tokens que se escriben a mano se guardan en el almacén de credenciales de Windows, cifrados con la sesión del usuario. Nunca en la configuración del puesto ni en la carpeta del equipo.
- **Motores permitidos.** El perfil del equipo puede limitar qué motores se usan en el proyecto (`chain.engines_allowed`); la elección de un puesto no lo salta.
- **Diagnóstico.** Un texto con todas las comprobaciones, sin credenciales ni rutas personales, para pedir ayuda.
- **Editor.** Detecta VS Code, la extensión de Copilot y la de Larry's Hoard, e instala esta última con un botón.
- **Probar.** Cada conexión tiene una prueba que solo lee: quién soy en la forja y en Jira, ramas del remoto, motor disponible, navegador.
- Respeta el proxy y los certificados del sistema.

## Navegador

Para lo que no tiene API, Larry's Hoard maneja el Edge o el Chrome del puesto con Playwright, con un perfil propio en el que se inicia sesión una vez. Es opcional y se instala desde **Conexiones**.

- **Capturas de evidencia.** Desde la ficha se captura una página y la imagen queda en la carpeta del equipo, visible para todos.
- **Recetas.** Secuencias de pasos descritas en el perfil (`browser_recipes`: ir, pulsar, escribir, esperar, leer, comprobar, capturar) que se ejecutan como un paso más de la bandeja.
- **Planning en línea.** Con el modo «navegador», el ID del ticket se escribe en la celda de la hoja en línea y se deja una captura. La receta incluida está probada contra una página de ensayo; contra una hoja real hay que validarla en el puesto.

## Análisis y métricas

- **Historias desde el informe de análisis.** Lee los informes de los checkouts enlazados y agrupa los avisos para que una historia arregle una cosa: los de una misma dependencia, con la versión que los cierra todos; los de código, por regla. Ordena por la peor severidad y no vuelve a ofrecer un grupo que ya tiene historia. Si el perfil indica el servidor de análisis y el proyecto de cada repositorio (`scans.sonar`), **Traer del servidor** baja los avisos abiertos y los guarda en el puesto, sin escribir nada en el checkout.
- **Métricas del equipo.** Del registro compartido: historias cerradas, tiempo de ciclo, tiempo hasta la primera PR, espera de revisión, cuántas pasan a la primera, cuánto papeleo se hizo con un botón, tiempo del motor, lo que más lleva esperando, dónde se para la cadena y pruebas inestables. Son horas de reloj y no salen del puesto.

## Buscar

`Ctrl K` busca historias, reglas, la biblioteca del equipo, **ajustes** y **documentación**. Un ajuste se encuentra por las palabras con que se piensa en él («token», «solo copilot», «campos obligatorios») y abre el sitio exacto donde se cambia: el campo de **Este puesto**, la sección de **Conexiones**, las **Reglas del equipo** o la clave del perfil con su valor actual. La documentación se lee dentro de la aplicación, por secciones.

## Cómo se comparte

- **Carpeta compartida** (lo normal): cada persona abre Larry's Hoard apuntando a la misma carpeta sincronizada. Cada una escribe solo en su propio fichero, así que el sincronizador no encuentra conflictos. No hace falta servidor ni abrir puertos.
- **Consulta por navegador.** En el anfitrión, abre `Compartir en red.cmd`. Larry's Hoard abre tu puesto personal en loopback. En **Compartir equipo**, copia la invitación de lectura con `#join=`. El visitante puede consultar y buscar historias, responsables, ramas y PR en la mesa compartida.
- **Colaboración desde un puesto propio.** El anfitrión revela una invitación distinta con `#sync=` en **Compartir equipo**. Cada colaborador abre Larry's Hoard en su propio ordenador, configura su identidad y perfil de proyecto y pega esa invitación en **Compartir equipo → Vincular puesto**. También puede ejecutar `python -m relevo serve --peer --open` y pegarla en la entrada privada. El puesto autorizado intercambia eventos del equipo y conserva su propia configuración, credenciales y herramientas.
- Las invitaciones se guardan en el almacén de credenciales del puesto. Distribuye la de sincronización sólo a los puestos de escritura de confianza. El servidor compartido utiliza HTTP en la red privada y las claves autorizan a quien las presenta. La atribución de los eventos del equipo depende de esos puestos de confianza. Al actualizar desde una versión con una sola clave, el anfitrión emite invitaciones nuevas y cada colaborador vuelve a vincular su puesto.

## Empezar

- Haz doble clic en **Probar la demo.cmd**. En el [puesto de Ana](http://127.0.0.1:8922/) puedes encargar la jornada completa. En el [puesto de Bea](http://127.0.0.1:8923/#story/DEMO-80) encontrarás una historia que requiere cambiar una librería y su consumidor. Ambos puestos conservan sus datos entre sesiones.
- `Abrir Larry's Hoard.cmd`: tu puesto. La primera vez, en **Este puesto**, indica dónde están el planning, la exportación de Jira y tus repositorios.

```
python -m relevo serve --as "Tu nombre" --team "C:\ruta\carpeta-compartida"
python -m relevo.mcp.server --data "%LOCALAPPDATA%\Relevo\puesto" --team "C:\ruta\carpeta-compartida" --as "Tu nombre"
```

## Las reglas de cada equipo

En **Reglas del equipo → Congelación de fusiones**, elige el equipo o un repositorio e introduce el inicio y el fin en UTC. La vista previa muestra esas horas en la zona de tu puesto. Durante la ventana puedes trabajar y abrir PR. Larry's Hoard espera para solicitar la fusión, incluidas las promociones. Al llegar la hora de fin, una cadena automática vuelve a comprobar la PR y sus aprobaciones. Las ventanas del equipo y del repositorio se aplican juntas en cada puesto que haya recibido las reglas.

Están en un fichero, `perfil.json`, dentro de la carpeta compartida: patrón de ticket y de rama, componentes con su base para la primera PR y su cadena de promoción, rama que hay que incorporar antes, hoja y columnas del planning, informes de análisis y severidades que bloquean. `perfil.demo.json` es un ejemplo inventado.

## Estructura

| Carpeta | Contenido |
| --- | --- |
| `relevo/core` | Registro de eventos, fichas, ruta, observación de git, hallazgos, bandeja, cadena, jornada, revisión de cambios, conexiones |
| `relevo/agents` | Motores (línea de comandos, ACP, demo) |
| `relevo/copilot` | Extensión para VS Code y su puente |
| `relevo/browser` | Navegador del puesto: capturas y recetas |
| `relevo/forge` | Jira y forja de pruebas para la demo y las pruebas |
| `relevo/excel` | Lectura y escritura de celdas de `.xlsx` |
| `relevo/connectors` | Jira y las dos forjas por API; exportación CSV de Jira |
| `relevo/sync` | Sincronización entre puestos por HTTP |
| `relevo/web` | Servidor y la interfaz |
| `relevo/mcp` | Servidor MCP |
| `tests` | `python -m unittest discover -s tests -t .` |

La API está descrita en `CONTRATO.md`.

## Qué entra en «Mi jornada»

La orden de la portada toma las asignaciones abiertas de la persona con evidencia del día. En Jira usa la creación de un ticket hoy que sigue asignado a esa persona o el historial de cambios de responsable desde el inicio del día. En el planning, configura `planning.columns.assigned_on` con el encabezado de la fecha de asignación. Admite fechas Excel, ISO y día/mes/año. El CSV de Jira puede incluir la columna «Fecha de asignación». La fecha de creación de una ficha local y el último cambio de estado quedan fuera del cálculo.

El equipo puede definir `jira.daily_jql` para identificar su propia cola diaria. El selector **Sólo asignadas hoy** prescinde de esa cola y exige evidencia de fecha. Los resultados identifican la fuente de cada inclusión y cuentan las asignaciones fuera del alcance. El planning usa la fecha local del puesto y Jira utiliza la zona horaria de la cuenta. **Consultar mis encargos** permite revisar la selección antes de iniciar trabajo.
