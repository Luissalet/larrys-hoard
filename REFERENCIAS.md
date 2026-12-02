# Referencias de diseño de Larry's Hoard

## Qué merece construir para este equipo

Kandev ya ofrece tareas, sesiones de agentes, diffs, comentarios y pasos de aprobación. Agent Orchestrator ya lleva una tarea de un worktree a una PR y reúne señales de CI y revisión. Son dos bases razonables para evaluar si la necesidad principal es supervisar agentes. La inversión propia de Larry's Hoard se justifica en otro tramo del día: averiguar de quién es una fila del planning, crear el Jira antes de la rama, elegir la base por componente, registrar la versión publicada y entregar un diff a otra persona sin repetir el turno del modelo. Un piloto debería medir los minutos que consume ese tramo en un encargo real. [Kandev](https://kandev.ai/) · [Agent Orchestrator](https://github.com/OrchestratorInc/agent-orchestrator)

## Elegir los encargos del día · Backstage

Las plantillas de Backstage recogen los parámetros de un trabajo y permiten simular las acciones que admiten ejecución en seco. En una jornada, el dato decisivo es el alcance: qué historias arrancarán y a qué repositorios y ramas afectarán. La consulta de Larry's Hoard muestra los encargos seleccionables. Al iniciar una selección, vuelve a leer las asignaciones antes de crear la primera ficha. Una historia recién llegada queda disponible para la próxima consulta. Un cambio en una historia seleccionada obliga a revisar el alcance. [Backstage Software Templates](https://backstage.io/docs/features/software-templates/) · [Dry Run Testing](https://backstage.io/docs/features/software-templates/dry-run-testing/)

## Corregir durante la revisión · Visual Studio Code

El editor permite revisar los cambios de un agente y comentar una parte concreta para pedirle una revisión. En Larry's Hoard el comentario queda vinculado a la propuesta que se está viendo. El nuevo resultado vuelve al visor. El revisor decide qué conservar antes de que la cadena pueda hacer el commit. Esto acorta un caso habitual: una parte del cambio sirve y a otra le falta una prueba. [Revisión de cambios en VS Code](https://code.visualstudio.com/docs/agents/run/review-code-edits)

## Elegir contexto con un presupuesto · Aider

Aider utiliza símbolos y relaciones entre archivos para elaborar un mapa que quepa en su presupuesto de tokens. Larry's Hoard emplea un criterio más sencillo: ordena rutas por coincidencia con el encargo y mide el texto con el contador del modelo de VS Code. Con un presupuesto configurado, acorta el inventario y comprueba cada petición antes de enviarla. El límite suma la selección de archivos y la petición sobre su contenido. [Mapa de repositorio de Aider](https://aider.chat/docs/repomap.html) · [API de modelos de VS Code](https://code.visualstudio.com/api/extension-guides/ai/language-model)

En los ajustes de VS Code busca `relevo.inputTokenBudget`. El valor se aplica al repositorio abierto. Cero conserva el límite propio del modelo por petición. La medición corresponde a tokens de entrada. Para evaluar ahorro en un piloto, compara historias equivalentes y registra también los minutos de revisión y las correcciones solicitadas.

## Seguir varias historias · GitHub Copilot

El listado de sesiones de Copilot permite seguir el trabajo en varios repositorios y abrir el detalle de una sesión. La bandeja **Necesita atención** de Larry's Hoard responde a una pregunta operativa distinta para cada ficha: quién tiene que actuar, qué evidencia explica la espera y dónde se toma la decisión. La vista se calcula a partir del estado registrado y permite abrir directamente la revisión o el paso pendiente. [Gestión de sesiones de GitHub Copilot](https://docs.github.com/en/enterprise-cloud%40latest/copilot/how-tos/copilot-on-github/use-copilot-agents/manage-and-track-agents)

Agent Orchestrator ofrece una comparación directa. Cada tarea dispone de agente, rama y worktree. Su tablero reúne las señales del agente, de CI y de la PR y devuelve el feedback al trabajador que lleva esa rama. En Larry's Hoard hay además decisiones previas a la PR, como comprobar la fila del planning, confirmar si hay que promover a través de `staging` y esperar a que se publique una librería. Esas esperas también pertenecen en la mesa del equipo. [Agent Orchestrator](https://github.com/OrchestratorInc/agent-orchestrator)

## Recuperarse tras un corte · Symphony y Temporal

Symphony describe cómo reconciliar el estado de los encargos, separar sus directorios y volver a asignar trabajo. Temporal recomienda que una actividad con efectos externos se pueda reintentar sin duplicarlos. Larry's Hoard conserva la intención de crear un ticket, subir una rama o abrir una PR. Si se pierde la respuesta, comprueba lo que existe en Jira o en la forja. Cuando la evidencia es insuficiente, conserva el estado pendiente para quien retome la ficha. [Especificación de Symphony](https://github.com/openai/symphony/blob/main/SPEC.md) · [Actividades de Temporal](https://docs.temporal.io/activities)

## Reglas del repositorio y ventanas de fusión

GitHub documenta instrucciones de repositorio para que Copilot respete las convenciones del proyecto. Larry's Hoard toma los archivos de instrucciones de la base Git compartida con la historia. La ficha muestra el commit y los archivos utilizados. Así se puede explicar por qué el motor siguió una regla aunque alguien haya editado las instrucciones en su propuesta. [Instrucciones de repositorio para GitHub Copilot](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/add-custom-instructions/add-repository-instructions)

GitLab documenta periodos de congelación para despliegues. En el flujo de este equipo también interesa detener una operación anterior: fusionar una PR a una rama que inicia una promoción. Las reglas de Larry's Hoard admiten una ventana de fusión por equipo o repositorio. Durante ese intervalo sigue siendo posible abrir y revisar PR. La cadena comprueba la ventana al llegar a la fusión. [Periodos de congelación en GitLab](https://docs.gitlab.com/user/project/releases/#prevent-unintentional-releases-by-setting-a-deploy-freeze)

La ventana controla las solicitudes de fusión de Larry's Hoard con las reglas disponibles en ese puesto. Para cubrir a otros clientes Git y a puestos desconectados, el equipo necesita aplicar también la política en la forja.

## Dos decisiones abiertas para un piloto corporativo

- **Continuidad de la conversación.** El adaptador ACP actual crea una sesión para cada tanda. El protocolo contempla recuperar sesiones cuando el agente ofrece esa capacidad. Antes de habilitarlo conviene verificar que la sesión corresponde al usuario, al motor y al checkout correctos, y qué ocurre si el agente pierde el historial. [Configuración de sesiones de ACP](https://agentclientprotocol.com/protocol/v1/session-setup)
- **Consumo facturado.** El tiempo y el contexto medidos permiten comparar encargos. Para asociar gasto a cada historia hará falta comprobar qué métricas devuelve el proveedor autorizado y cómo se relacionan con el contrato de la organización. [Uso y facturación en Copilot SDK](https://docs.github.com/en/copilot/how-tos/copilot-sdk/features/usage-and-billing)
