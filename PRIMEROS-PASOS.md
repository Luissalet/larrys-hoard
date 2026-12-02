# Preparar un puesto Windows

1. En el Explorador, pulsa **Extraer todo** sobre **larrys-hoard-portable.zip**. Abre la carpeta extraída y haz doble clic en **Configurar este puesto.cmd**. Necesitas un Python 3.10 o posterior autorizado con su biblioteca estándar. Los cuatro lanzadores buscan primero la ruta indicada en la variable de usuario `RELEVO_PYTHON`, después el archivo `python\python.exe` al lado de los lanzadores y, por último, los comandos `py` y `python` del puesto.
2. Escribe tu nombre exactamente como aparece en el planning. En **Carpeta del equipo**, selecciona una carpeta existente. Para trabajar con otras personas, cada puesto selecciona su copia de la misma carpeta sincronizada de equipo. Para probar en solitario, puedes conservar la carpeta que propone el asistente.
3. Usa **Explorar** para seleccionar un checkout, una exportación de Jira en CSV UTF-8 o un planning XLSX. En un planning en línea, elige **Manual**. Si tu equipo usa un perfil, la carpeta contiene su `perfil.json`. Puedes crear uno desde el propio tablero.
4. Selecciona el asistente de código si lo vas a usar. Con GitHub Copilot en VS Code, abre el checkout en el editor y selecciona **Larry's Hoard: Conectar modelo** si tu puesto ya tiene la extensión correspondiente. Puedes trabajar con el tablero sin conectar un modelo.
5. Pulsa **Comprobar configuración**. Lee el resultado de cada fuente. El diagnóstico comprueba el checkout y las exportaciones en este PC. La prueba de acceso al Jira en línea o al motor se inicia expresamente desde **Conexiones**.
6. Pulsa **Guardar puesto**. En la primera apertura, el tablero se abre con la configuración que acabas de elegir. Mantén abierta la consola del servidor mientras trabajas. Para detenerlo, usa **Ctrl+C**. La configuración se guarda en **%LOCALAPPDATA%\Relevo\puesto**.

En las siguientes sesiones abre **Abrir Larry's Hoard.cmd**. Desde el tablero puedes volver al asistente. Si cambias la identidad o carpeta de un puesto que ya está funcionando, cierra su servidor y vuelve a abrir Larry's Hoard. Al cambiar de carpeta, las fichas anteriores siguen en la carpeta de su equipo.

Para preparar otro ordenador, abre el asistente y pulsa **Descargar Larry's Hoard para otro puesto**. Cada persona configura su identidad y las rutas de su equipo al extraer el paquete.

Si Jira y el planning te identifican de forma distinta, abre **Jira o el planning muestran otro nombre** en el asistente. Añade cada nombre completo en su fuente. Las coincidencias admiten mayúsculas y espacios equivalentes y conservan los acentos. Si en Jira hay personas con el mismo nombre, indica el ID de tu cuenta o tu usuario exacto. En un CSV puedes exportar la columna **Assignee ID**. Los alias se guardan en tu puesto y sólo sirven para encontrar asignaciones. Las aprobaciones y los permisos de fusión se comprueban con la cuenta autenticada en la forja.

## Usar el Python portátil del equipo

Si soporte te ha entregado un intérprete ya extraído, coloca su carpeta completa junto a **Configurar este puesto.cmd** y llámala **python**. Comprueba en el Explorador que contiene **python.exe** y los demás archivos de esa distribución. Las rutas con espacios están admitidas.

Si el intérprete debe quedarse en su ubicación actual, busca **Editar las variables de entorno de tu cuenta** en el menú Inicio de Windows. En **Variables de usuario → Nueva**, escribe **RELEVO_PYTHON** como nombre y la ruta completa al **python.exe** como valor, sin comillas. Vuelve a abrir el lanzador desde el Explorador. Los intérpretes portátiles se ejecutan en modo aislado. El asistente usa el navegador y su explorador de carpetas funciona con la biblioteca estándar. La demo y las operaciones sobre repositorios requieren que Git esté disponible en ese puesto. Consulta con soporte si una política del equipo impide iniciar alguno de los ejecutables.

## Una jornada entre dos personas

Para empezar por un solo encargo, pulsa **Consultar mis encargos**, marca la casilla de **Contar los campos del lote** y pulsa **Iniciar selección (1)**. Cuando el motor termine, abre **Necesita atención → Mi puesto → Revisar diff**. Usa **Pedir cambios** para comentar la propuesta o añade un comentario al fragmento correspondiente. El ejemplo **Trata también el lote vacío** añade una prueba en el motor de demostración. Revisa de nuevo antes de aplicar la selección.

Puedes consultar los precedentes de estas decisiones dentro de la aplicación. Pulsa **Ctrl K** y busca **inspiraciones** o el nombre de un proyecto, como **Backstage**.

1. Abre **Probar la demo.cmd** y entra en el puesto de Ana. Escribe «Consulta mi jornada» para comprobar qué ha encontrado Larry's Hoard. Después envía el encargo que propone la pantalla de inicio. Abre una ficha, revisa el diff, conserva o descarta cambios y aplica la selección. La cadena ejecuta las comprobaciones y prepara la primera PR con el resultado aceptado.
2. Si el proceso se cierra en mitad del trabajo, abre la misma carpeta de puesto y repite el encargo. La ficha conserva el último paso. Si Jira o la forja recibieron una petición justo antes del corte, Larry's Hoard contrasta el resultado antes de repetirla. Cuando el resultado sigue sin conocerse, la ficha explica qué verificar.
3. Para pasar un diff a otra persona, abre primero ambos puestos. En **Cadena**, elige **Entregar trabajo**, selecciona el destino y comprueba qué archivos vas a compartir. En el segundo puesto pulsa **Recibir trabajo**. La revisión conserva las selecciones ya hechas. Los dos puestos necesitan copias del repositorio con una base Git común y acceso al paquete de cambios en la carpeta del equipo. Un enlace de sincronización de eventos por sí solo no transporta ese paquete. Si el disco original se pierde antes de entregar o publicar los cambios, los cambios privados requieren recuperar ese disco o una copia.
4. Para un encargo que cambia una librería y su consumidor, abre el desglose en la ficha padre. Prepara las dos fichas, crea o vincula sus tickets y empieza por la librería. Tras fusionar su primera PR, registra la versión publicada y su evidencia. Así el puesto del consumidor puede empezar con la versión concreta, revisar su propio diff y abrir la PR en su rama de integración.
5. En **Medición**, registra los minutos que has dedicado a revisar o desbloquear la historia. Larry's Hoard muestra aparte los segundos del motor y los tokens de entrada que haya comunicado el editor. Para medir ahorro, compara con el mismo tipo de encargo tramitado manualmente.

### Probar la versión 1.6.0 con Ana y Bea

En el [puesto de Bea](http://127.0.0.1:8923/#story/DEMO-80), abre **Preparar dos fichas enlazadas**, crea el ticket de cada ficha e inicia la librería. Abre su ficha para revisar y aplicar el diff. En el [puesto de Ana](http://127.0.0.1:8922/), abre **Fusiones** y aprueba la PR de Bea. Regresa a la ficha padre de Bea, sigue **Abrir PR**, comprueba el commit y los checks y pulsa **Fusionar esta PR**.

La página de la PR fusionada muestra el SHA-256 del módulo de demostración. Copia la dirección de **Descargar módulo de la librería** y úsala como referencia al **Registrar versión publicada** con la versión `1.6.0`. Inicia el consumidor y revisa su diff. La segunda PR va a `staging`. En un proyecto de empresa, la referencia de publicación procede de su registro de paquetes.
