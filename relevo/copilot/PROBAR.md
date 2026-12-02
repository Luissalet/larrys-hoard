# Probar la jornada y conectar GitHub Copilot

Abre **Probar la demo.cmd** en la raíz de Larry's Hoard. La mesa de Ana incorpora una asignación del planning sin ticket y otras que ya figuran en Jira. La demo conserva los datos al volver a abrirse. La mesa de Bea permite comprobar el relevo desde una segunda sesión.

## La primera orden

1. En **Mi jornada**, pulsa **Consultar mis encargos** para ver el reparto. También puedes enviar directamente «Mira qué me han encargado hoy, crea las tareas de Jira y las ramas en los repos que toquen y ponte a ello».
2. Abre una ficha desde los resultados. Comprueba qué ticket reutilizó o creó, el repositorio, la base y el worktree. El checkout habitual puede conservar cambios locales mientras Larry's Hoard trabaja.
3. Cuando aparezca la revisión, compara el código y decide qué conservar o descartar. Tras resolver el lote, continúa hasta la primera PR. Ahí termina el alcance de esa orden. Las revisiones del equipo, los checks y las promociones se gestionan desde la ficha y la vista de fusiones.
4. Compara el resultado en el planning y en la mesa de la segunda persona. Las tareas sin datos suficientes indican qué falta para poder empezarlas.

## Usar los modelos de la cuenta del editor

El equipo que actúa de anfitrión necesita Larry's Hoard, Git y VS Code con acceso a GitHub Copilot. La extensión y Larry's Hoard se ejecutan en el mismo equipo y bajo la misma cuenta del sistema. En un entorno Remote SSH o WSL deben compartir ese mismo host y los checkouts.

1. En **Este puesto → Conectar los modelos de mi VS Code**, descarga el VSIX. En el editor, abre **Extensiones → … → Instalar desde VSIX** y selecciónalo, cuando el puesto permita extensiones internas.
2. Abre el checkout en una ventana de confianza y ejecuta **Larry's Hoard: Conectar modelo de GitHub Copilot** desde la paleta. La lista procede de los modelos que el proveedor Copilot ofrece a esa ventana. Elige uno y acepta el consentimiento del editor cuando lo solicite.
3. Vuelve a abrir **Este puesto**, selecciona **GitHub Copilot · modelo conectado en VS Code** y guarda. El campo opcional de modelo admite el ID exacto del selector. Vacío utiliza el modelo elegido en el editor. Cada repositorio puede vincular su propia ventana.
4. Envía la orden de jornada. En **Cadena**, el turno del motor indica el modelo que respondió, el número de archivos y los tokens de entrada que contó el editor. La conexión se puede cerrar con **Larry's Hoard: Desconectar modelo**.

La extensión usa una conexión autenticada en el loopback del puesto, vinculada al directorio Git común del checkout y sus worktrees. El modelo recibe el encargo y un inventario acotado de rutas. En un segundo turno recibe el contenido de hasta ocho archivos seleccionados. Las ediciones se aplican juntas tras comprobar que el contenido sigue correspondiendo a la propuesta. Las operaciones de commit, publicación y fusión corresponden a la cadena. Los tokens de entrada contados por el editor sirven para medir contexto. La facturación depende del plan y del proveedor.

## Bases investigadas y decisiones

En VS Code, abre los ajustes y busca `relevo.inputTokenBudget`. Desde el VSIX 0.2.0 puedes limitar la suma de tokens de entrada de la selección de archivos y de la solicitud de edición o revisión. El editor cuenta cada petición antes de enviarla. Si el inventario consume más de la mitad del límite, el puesto lo reduce dando prioridad a las rutas relacionadas con el encargo. Si el contenido elegido supera lo que queda, el turno se detiene y el registro muestra el motivo. El valor inicial es cero. El límite es independiente en cada tanda y se aplica al adaptador del editor.

| Referencia primaria | Qué resuelve en Larry's Hoard |
| --- | --- |
| [Symphony · especificación del orquestador](https://github.com/openai/symphony/blob/main/SPEC.md) | Separar la asignación del ticket, la ejecución por tarea y la reconciliación de lo que ya ocurrió. Cada ficha trabaja en su propio directorio Git. |
| [VS Code · API de modelos de lenguaje](https://code.visualstudio.com/api/extension-guides/ai/language-model) | Descubrir los modelos de Copilot de la cuenta del editor, respetar consentimiento y cancelación, contar el contexto y recoger la respuesta incremental. |
| [VS Code · revisión de cambios de agentes](https://code.visualstudio.com/docs/agents/run/review-code-edits) | Resolver cambios por fragmento, archivo o lote y separar esa decisión del commit y de la aprobación posterior de la PR. |
| [Aider · integración con Git](https://aider.chat/docs/git.html) y [Git · aplicación de parches](https://git-scm.com/docs/git-apply) | Usar Git para delimitar el trabajo del agente y comprobar que un parche todavía se puede aplicar íntegramente. |
| [GitHub · Copilot CLI programático](https://docs.github.com/en/copilot/reference/copilot-cli-reference/cli-programmatic-reference) y [SDK oficial](https://github.com/microsoft/copilot-sdk) | El puesto puede usar el adaptador CLI si dispone del ejecutable y de autorización. El VSIX utiliza la sesión del editor. El SDK es otra opción para una futura integración de servicio. |
| [GitHub · API de checks](https://docs.github.com/en/rest/checks/runs) y [API de pull requests](https://docs.github.com/en/rest/pulls/pulls#merge-a-pull-request) | Consultar estados y check-runs y enviar al merge el SHA que se verificó. Un cambio remoto invalida la decisión anterior. |

## Alcance verificado

La demo usa repositorios Git en disco y un servicio local que representa Jira y GitHub. El motor de muestra produce cambios preparados y permite ensayar sin conexión corporativa. La prueba del VSIX ejercita el código de la extensión, la selección de modelo, el puente HTTP y el worktree contra un doble de la API del editor. La autenticación, el catálogo y el consumo de una cuenta corporativa requieren un puesto con esa cuenta.

El archivo VSIX está junto a esta guía. Desde la raíz, `python -B -m relevo.copilot.package` lo reconstruye con la biblioteca estándar.

