[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · [Français](README.fr.md) · **Español**

[Cómo ejecutar esta versión](#cómo-ejecutar-esta-versión) ·
[Código fuente](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand) ·
[FreeHand Discord](https://discord.gg/FPwy4egNnw)

# Freehand · Edición REDNIGHT

Vuelve a una conversación con un marcador, comprueba los cambios en otro árbol de trabajo y cita una zona
concreta de una imagen o un fotograma de una animación.

Esta edición comunitaria de Microsoft Freehand no es una versión oficial de Microsoft.

[Vista previa y anotación de imágenes](#03-vista-previa-y-anotación-de-imágenes) ·
[Habilidades en línea](#05-habilidades-en-línea) ·
[Panel de tareas](#07-panel-de-tareas) ·
[Bot](#09-bot) ·
[Flujo de trabajo](#10-flujo-de-trabajo) ·
[Lista de funciones (en chino)](docs/local-features.md)

> **La rama predeterminada es `local-dev`.** Clona este repositorio para obtener la edición REDNIGHT.
> Algunas capturas muestran la [rama de desarrollo](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability).
> Los botones y su posición pueden variar en la rama predeterminada.

![Árbol de conversaciones, cronología y diagrama SVG de un fallo de caché](docs/assets/rednight/conversations-en.png)

## Guía de funciones

| Función | Qué puedes hacer |
| --- | --- |
| [01 Cronología y marcadores](#01-cronología-y-marcadores) | Volver a una pregunta o un punto de la respuesta |
| [02 Árboles de trabajo y versiones](#02-árboles-de-trabajo-y-versiones) | Elegir el sentido de la fusión |
| [03 Vista previa y anotación de imágenes](#03-vista-previa-y-anotación-de-imágenes) | Citar una zona o un fotograma |
| [04 Proyectos](#04-proyectos) | Cargar conversaciones, consultar commits y gestionar las reglas del proyecto |
| [05 Habilidades en línea](#05-habilidades-en-línea) | Elegir una habilidad de una biblioteca de GitHub |
| [06 Árbol de conversaciones](#06-árbol-de-conversaciones) | Agrupar y citar conversaciones |
| [07 Panel de tareas](#07-panel-de-tareas) | Convertir documentos en tareas que puedas validar |
| [08 Tareas programadas](#08-tareas-programadas) | Retomar la conversación original a una hora concreta |
| [09 Bot](#09-bot) | Asignar una función y memoria propias a una conversación |
| [10 Flujo de trabajo](#10-flujo-de-trabajo) | Ejecutar en orden la cola de cada árbol de trabajo |

[Otras funciones](#otras-funciones) ·
Modos de conversación · Preguntas de la IA · Prefijos de rama ·
Buscar ramas y marcadores · Uso del contexto · Umbral de compresión

## 01 Cronología y marcadores

**Volver a una pregunta o a una línea de una respuesta larga.**

- **Mejora**: Pasa el cursor sobre los últimos 64 turnos para leer las preguntas y haz clic para saltar a una de
  ellas. Al cambiar de conversación se conserva la posición de lectura.
- **Novedad**: Guarda un marcador por turno. En el turno actual señala la línea que estás leyendo y en los demás,
  la pregunta. Haz clic con el botón derecho para eliminarlo.

> **Ejemplo**: Guarda el uso de JPEG como alternativa en el turno 2 y las comprobaciones previas a la publicación
> en el 5.

![Dos marcadores en un grupo de seis turnos](docs/assets/rednight/bookmarks-en.png)

<details>
<summary>Más vistas: Vista previa de la pregunta y salto a la respuesta</summary>

![Vista previa de la pregunta y salto a la respuesta](docs/assets/rednight/timeline-en.gif)

</details>

<details>
<summary>Citar una frase para hacer otra pregunta</summary>

Vuelve a la respuesta desde un marcador y selecciona una frase. Pulsa la barra espaciadora o haz clic derecho y
elige **Añadir cita**. La cita se inserta en el cursor. El borrador muestra una etiqueta breve, pero el mensaje
incluye todo el texto seleccionado.

> **Ejemplo**: cita «Si el navegador no admite WebP, devuelve un JPEG» y pregunta:
> «¿Cómo definimos la clave de caché?».

![La frase sobre JPEG seleccionada e insertada en el borrador](docs/assets/rednight/excerpt-en.png)

</details>

<details>
<summary>Prueba local: de 39,47 s a 174 ms para abrir una conversación de 3520 eventos</summary>

La prueba se hizo con Chrome en un Mac con procesador Intel. Se alternó entre una conversación breve y otra simulada
con 1600 llamadas a herramientas. Se midió el tiempo desde el clic en la barra lateral hasta el segundo fotograma tras
mostrar el historial. Para los cambios repetidos se tomó la mediana de tres mediciones.

| Métrica | Antes | Tras la primera optimización |
| --- | ---: | ---: |
| Primera apertura | 39,47 s | 174 ms |
| Cambio de conversación (mediana) | 40,18 s | 62,5 ms |
| Tamaño de la respuesta inicial | 11,83 MB | 13,16 KB |

En una prueba aparte del índice incremental se alternó entre dos conversaciones simuladas de 50 000 eventos cada una.
La mediana de 500 cambios fue de **46,7 ms**. Son mediciones realizadas en distintas etapas del desarrollo en un solo
equipo. No garantizan el rendimiento de la versión actual ni el que obtendrás en otros equipos.

</details>

## 02 Árboles de trabajo y versiones

**Separar los cambios y comprobar el sentido de la fusión.**

- **Mejora**: Cambia de directorio sin perder la conversación. El panel del repositorio muestra cambios,
  historial, ramas, remotos y árboles de trabajo.
- **Novedad**: Crea un árbol de Git o una copia Mercurial Share por tarea. Puedes incorporar cambios de la rama
  principal o fusionar en ella el trabajo verificado. Elegir la rama no inicia la fusión.

> **Ejemplo**: Prueba la caché y los formatos de imagen en directorios distintos. Incorpora `main` a tu rama y
> luego decide si quieres fusionarla con la principal.

![Cambiar de árbol de trabajo](docs/assets/rednight/worktrees-en.png)

<details>
<summary>Más vistas: Fusionar en ambos sentidos · Ramas de Git · Ramas y marcadores de Mercurial</summary>

![Fusionar en ambos sentidos](docs/assets/rednight/merge-en.png)

Usa `git worktree list` para ver las copias de Git o `hg root` para ubicar la copia actual de Mercurial.

![Ramas de Git](docs/assets/rednight/git-en.png)

![Ramas y marcadores de Mercurial](docs/assets/rednight/hg-en.png)

</details>

## 03 Vista previa y anotación de imágenes

**Señalar una zona de una imagen o un fotograma.**

- **Mejora**: Las respuestas muestran los SVG estáticos locales compatibles de hasta 2 MB. Abre el visor para
  ampliar, desplazar, cambiar el fondo o consultar el código fuente.
- **Novedad**: Arrastra con el botón central, o con el izquierdo mientras pulsas **Alt** (**Opción** en Mac).
  Pulsa **Espacio** o usa el menú contextual. En navegadores compatibles, al pausar un GIF, WebP animado o APNG
  se incluyen el instante y el número de fotograma.

> **Ejemplo**: Selecciona la caché del diagrama y pregunta cómo distingue los tamaños. La cita incluye la ruta y
> las coordenadas en píxeles del original, no una copia recortada.

![Selección y cita de una zona](docs/assets/rednight/annotate-en.png)

![La zona en el cuadro de texto](docs/assets/rednight/quote-en.png)

<details>
<summary>Más vistas: Fotogramas y vista previa de SVG</summary>

![Pausa a los 1,250 s en el segundo fotograma](docs/assets/rednight/region-en.png)

![Visor y código SVG](docs/assets/rednight/viewer-en.png)

![Ruta en la versión original 31462c9](docs/assets/rednight/before-en.png)

![El mismo SVG en la respuesta](docs/assets/rednight/after-en.png)

</details>

## 04 Proyectos

**Haz clic en el nombre del proyecto en el árbol para abrir el panel derecho sin entrar en una conversación.**

[Carga bajo demanda](#carga-bajo-demanda) ·
[Estadísticas de commits](#estadísticas-de-commits) ·
[Memoria y reglas del proyecto](#memoria-y-reglas-del-proyecto)

### Carga bajo demanda

- **Mejora**: Elige **Unload project** en el menú lateral. El nombre del proyecto sigue visible y abre su página.
  No se borran ni archivan las conversaciones y las tareas programadas siguen activas.
- **Novedad**: Pulsa **Unloaded** para volver a cargar las conversaciones. Si abres un resultado del proyecto en
  la búsqueda global, también se carga automáticamente.

> **Ejemplo**: Mientras escribes en `release-notes`, deja `edge-atlas` sin cargar. Al volver a abrir *Cache policy*,
> encontrarás el borrador que dejaste pendiente.

| Antes | Después |
| --- | --- |
| ![Árbol abierto](docs/assets/rednight/loaded-en.png) | ![Solo proyecto](docs/assets/rednight/unloaded-en.png) |

### Estadísticas de commits

> Las estadísticas están en la [rama de desarrollo](https://github.com/REDNIGHT/FreeHand/tree/sync/upstream-stability),
> pero aún no en la rama predeterminada `local-dev`.

Elige **Commit stats** en el panel derecho para consultar los commits de hoy, de esta semana y de este mes en el
repositorio local de Git o Mercurial. No hace falta cargar las conversaciones del proyecto.

- **Por día o por semana**: cada página muestra la tendencia, el total, la media y el máximo de 30 días o 12 semanas.
  Pasa el cursor sobre un punto para ver la fecha y la cantidad. Usa las flechas para consultar períodos anteriores.
- **Excluir commits de fusión**: el resumen y el gráfico se actualizan a la vez. En este ejemplo, el total de 30 días
  pasa de 187 a 130.

![Commits de hoy, de la semana y del mes y tendencia de 30 días](docs/assets/rednight/commits-day-en.png)

<details>
<summary>Ver tendencias por día y por semana sin fusiones</summary>

![130 commits en 30 días sin fusiones](docs/assets/rednight/commits-filtered-en.png)

![Tendencia de 12 semanas sin fusiones](docs/assets/rednight/commits-week-en.png)

</details>

### Memoria y reglas del proyecto

- **Mejora**: Abre las reglas del proyecto para la IA y consulta o edita `AGENTS.md`. Ver otro archivo no cambia
  las reglas que carga la conversación.
- **Novedad**: Activa la memoria del proyecto para que las conversaciones del mismo proyecto compartan tus notas
  a partir del siguiente turno.

> **Ejemplo**: Guarda en la memoria la proporción de las miniaturas y en el archivo de reglas, las pruebas que
> deben ejecutarse antes de publicar.

![Notas compartidas del proyecto](docs/assets/rednight/memory-en.png)

<details>
<summary>Más vistas: Vista previa del archivo de reglas</summary>

![Vista previa del archivo de reglas](docs/assets/rednight/rules-en.png)

</details>

## 05 Habilidades en línea

**Elegir una habilidad de una biblioteca de GitHub.**

- **Mejora**: En la configuración puedes ver el origen y el número de habilidades de cada biblioteca. Actualízala
  o desactívala sin eliminarla.
- **Novedad**: Añade una biblioteca pública de GitHub de confianza y actívala. Escribe `//` para filtrar por
  nombre y consultar la descripción y el origen de cada habilidad.

> **Ejemplo**: Elige `//image-audit` de la biblioteca de ejemplo Edge Atlas para revisar tamaños y formatos
> alternativos. Las opciones dependen de las bibliotecas activas.

![Activar y actualizar una biblioteca](docs/assets/rednight/library-en.png)

![Elegir una habilidad entre las sugerencias](docs/assets/rednight/skills-en.png)

## 06 Árbol de conversaciones

**Agrupar conversaciones y citar otras discusiones.**

- **Mejora**: Arrastra las conversaciones para cambiar el orden y la jerarquía. Los grupos contraídos siguen
  mostrando el estado de sus tareas.
- **Novedad**: Utiliza un nodo vacío para agrupar conversaciones. Arrastra otra conversación al cuadro de texto
  para citarla sin copiar su historial.

> **Ejemplo**: Agrupa la ruta de las solicitudes, la caché y los formatos bajo la distribución de imágenes. Cita
> la política de caché al analizar la ruta.

![Conversaciones principales y secundarias](docs/assets/rednight/tree-en.png)

<details>
<summary>Más vistas: Referencia en el cuadro de texto</summary>

![Referencia en el cuadro de texto](docs/assets/rednight/reference-en.png)

</details>

## 07 Panel de tareas

**Convertir documentos en tareas que puedas validar.**

- **Mejora**: Ordena por prioridad, actividad reciente o valor y dificultad. Cada tarjeta indica el progreso y la
  siguiente acción; el panel muestra el porcentaje total completado.
- **Novedad**: Elige varias carpetas y pide a la IA que identifique las tareas nuevas. Se guardan en `.tasks/`
  del árbol de trabajo.
- **Reanudar una tarea**: La rama predeterminada (`local-dev`) pide confirmación. En la rama de desarrollo,
  **Ejecutar** añade los datos de la tarea al borrador actual sin enviarlo ni crear una conversación hija.

> **Ejemplo**: Dos de cinco tareas están completas. Una espera validación, las miniaturas van al 65 % y la última
> depende de qué navegadores deben ser compatibles.

![Progreso global y estado de las tareas](docs/assets/rednight/tasks-en.png)

<details>
<summary>Rama predeterminada: ¿seguir en esta conversación o abrir una conversación hija?</summary>

En una conversación normal, pulsa **Continuar** junto a **Responsive thumbnails** y revisa el árbol de trabajo
y el progreso. Para tratar la tarea por separado, marca **Ejecutar en una nueva subconversación** antes de pulsar
**Confirmar ejecución**. Si no marcas la casilla, la tarea continúa en la conversación actual.

![Miniaturas al 65 % con la opción de conversación hija marcada](docs/assets/rednight/task-confirm-en.png)

</details>

## 08 Tareas programadas

**Retomar la conversación original a una hora concreta.**

- **Mejora**: Elige un intervalo o una hora. Se mantienen el historial, el modelo y el directorio. Si la
  conversación está ocupada, se omite esa ejecución de forma predeterminada.
- **Novedad**: Cada conversación admite un plan. Con tu autorización expresa, la IA puede programar la próxima
  ejecución, pausar el plan o finalizarlo al terminar el turno.

> **Ejemplo**: Pide que se compruebe el informe de carga dentro de 30 minutos. Si aún no hay resultados, puedes
> permitir que se programe otra revisión.

![Mensaje, horario y permisos](docs/assets/rednight/schedule-en.png)

> **Las tareas usan los permisos de la conversación y actúan directamente en el directorio de trabajo.**
> El servicio local debe estar en ejecución.
> La ejecución sin supervisión solo se autoriza al pulsar **Save and enable** (guardar y activar). Las llamadas
> programadas al modelo pueden tener coste y no tienen un límite diario específico. Si cambias de árbol de
> trabajo, el plan se pausa.
> [Guía de programación de tareas en chino](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 09 Bot

**Asignar una función y memoria propias a una conversación.**

- **Mejora**: Activa Bot en una conversación existente para consultar su función, sus notas y su tarea periódica
  en el mismo panel. Al desactivarlo se conservan los ajustes.
- **Novedad**: Guarda criterios de revisión específicos de esa conversación. Si la IA reorganiza la memoria,
  revisa y edita la propuesta antes de aceptar que sustituya al texto original.

> **Ejemplo**: Encarga al Bot que revise la caducidad de la caché y las pruebas de JPEG como alternativa antes de
> recomendar la publicación.

![Función, memoria y próxima ejecución](docs/assets/rednight/bot-en.png)

## 10 Flujo de trabajo

En la barra lateral, el panel se llama **Waterfall** en la rama predeterminada y **Workflow** en la de desarrollo.

**Ejecutar en orden la cola de cada árbol de trabajo.**

- **Mejora**: Cada columna muestra un flujo con sus tareas en preparación, en cola, en ejecución y terminadas.
  Pausa o reanuda cada flujo de forma independiente.
- **Novedad**: Vincula un flujo a un árbol de trabajo. Si el directorio o la rama no coinciden, el flujo se
  detiene sin saltarse la tarea. Solo ese flujo comparte su memoria.

> **Ejemplo**: En `checks` ya se registró la referencia inicial. El simulacro de reversión está en marcha y las
> pruebas de carga y de funcionamiento siguen en cola.

![Workflow: tres colas independientes para tres árboles de trabajo](docs/assets/rednight/board-en.png)

<details>
<summary>Más vistas: Notas compartidas por el flujo</summary>

![Notas compartidas por el flujo](docs/assets/rednight/flow-notes-en.png)

</details>

## Otras funciones

Despliega cada apartado para ver su captura.

<details>
<summary>Modos de conversación</summary>

Elige el modo normal, de solo lectura o de envío bloqueado. El modo de solo lectura ayuda a evitar cambios
accidentales, pero no aísla el entorno.

![Modos de conversación](docs/assets/rednight/modes-en.png)

</details>

<details>
<summary>Preguntas de la IA</summary>

Elige una de las opciones o escribe tu propia respuesta. Si hay varias preguntas, respóndelas una a una.

![Preguntas de la IA](docs/assets/rednight/ask-en.png)

</details>

<details>
<summary>Prefijos de rama</summary>

Selecciona `feature` entre los prefijos recientes o habituales y añade `image-cache` para obtener
`feature/image-cache`.

![Prefijos de rama](docs/assets/rednight/prefix-en.png)

</details>

<details>
<summary>Buscar ramas y marcadores</summary>

Busca ramas en Git o, en Mercurial, busca a la vez ramas con nombre y marcadores.

En la versión de desarrollo, puedes activar **AI auto-commit** aquí para el directorio de trabajo actual.
La fusión automática requiere un permiso aparte.

![A la izquierda, ramas de Git; a la derecha, ramas y marcadores de Mercurial](docs/assets/rednight/picker-en.png)

</details>

<details>
<summary>Uso del contexto</summary>

Compara el consumo, la ventana y el umbral de compresión. Aquí se usaron 48.000 de 128.000 tokens (37,5 %) y el
umbral es del 80 %.

![Uso del contexto](docs/assets/rednight/budget-en.png)

</details>

<details>
<summary>Umbral de compresión</summary>

Ajusta solo esta conversación. El 75 % se guarda como 96.000 tokens. Si cambia el tamaño de la ventana, también
cambia el porcentaje.

![Umbral de compresión](docs/assets/rednight/slider-en.png)

</details>

## Cómo ejecutar esta versión

Instala Git y [uv](https://docs.astral.sh/uv/) y ejecuta estos comandos en macOS, Linux o WSL2:

```bash
git clone https://github.com/REDNIGHT/FreeHand.git
cd FreeHand
uv sync --frozen
export FREEHAND_HOME="$HOME/.freehand-rednight"
uv run --frozen freehand web
```

Si prefieres la interfaz de terminal, sustituye la última línea por `uv run --frozen freehand`. Configura el modelo
la primera vez. Define el mismo valor de `FREEHAND_HOME` en cada terminal nueva. Esta variable separa los ajustes y
las conversaciones, **no los archivos del proyecto**. Tampoco aísla la ejecución de comandos en conversaciones
ordinarias. Abre solo proyectos de confianza.

La [aplicación de escritorio](desktop/README.md) funciona en macOS, Linux x64 y Windows x64 (versión preliminar).
Para ejecutarla desde el código fuente necesitas Node 22.12 o posterior y el comando `freehand` en el `PATH`.

**[Windows nativo](docs/windows.md) (versión preliminar 0.2.1):** requiere Freehand 0.2.0 o posterior.
Instala Git for Windows y uv. Para usar REDNIGHT,
ejecuta `.\install.ps1` en PowerShell desde la raíz de este repositorio y comprueba Git Bash con `freehand doctor`.
`uv tool install --python 3.12 freehand-ai` instala la versión de Microsoft, **no** la de REDNIGHT.

La web y la aplicación de escritorio ofrecen [16 idiomas](docs/workbench.md#interface-languages).
En **Ajustes → General**, los avisos de progreso, las preguntas del modelo y las sugerencias para la próxima pregunta
se aplican a todas las conversaciones desde el turno siguiente sin cambiar el resumen automático de cada una.

En Windows, cerrar la ventana oculta la aplicación en la bandeja del sistema si está disponible. **Ctrl+Q** comprueba
que no queden tareas ni terminales integrados en ejecución, guarda los borradores y cierra la aplicación y el servicio
local. [Guía de Windows](docs/windows.md)

<details>
<summary>Fiabilidad y gestión de recursos</summary>

- **Llamadas a herramientas y recuperación.** En `local-dev`, al editar o rebobinar una conversación de OpenAI
  Responses, Freehand comprueba que cada llamada tenga su resultado y viceversa. Rechaza los cambios que rompen esas
  parejas y guarda una copia de los datos dañados para reducir los errores HTTP 400 repetidos. La rama de desarrollo
  usa el motor de Microsoft y deja que la API del modelo valide los cambios sin rechazarlos antes en el equipo local.
- **Índice del historial.** Se reutiliza un índice incremental en disco y se libera la memoria al terminar cada
  solicitud. La salida de las herramientas se carga por bloques al desplegarla sin acortar el contexto del modelo.
- **Deshacer y recuperar espacio.** Retrocede solo en la conversación o revisa primero los archivos afectados.
  Las instantáneas excluyen archivos de más de 10 MiB y descargas parciales. `freehand gc --snapshots` solo muestra
  qué se puede limpiar. Añade `--yes` para recuperar espacio sin caducar los puntos todavía en uso.
  [Deshacer y limpiar](docs/usage.md#undo)
- **Borradores.** Se conservan los últimos 40 borradores de texto editados. Los adjuntos del primer mensaje se pueden
  recuperar hasta que el servicio confirme el envío. Los comandos de shell que no se inician vuelven a su conversación
  sin sobrescribir borradores más recientes.

</details>

| Rama | Finalidad |
| --- | --- |
| [`local-dev`](https://github.com/REDNIGHT/FreeHand/tree/local-dev) | Rama predeterminada · versión integrada |
| `main` | Instantánea de la versión de Microsoft sin las funciones de REDNIGHT |
| `pr/729-svg-preview` | [Contribución SVG nº 758](https://github.com/microsoft/FreeHand/pull/758) |

## Acerca del proyecto original

Gracias al equipo de Microsoft Freehand y a quienes contribuyen al proyecto. Las capturas muestran un proyecto
ficticio, `edge-atlas`, y conversaciones simuladas.

[README original en español](https://github.com/microsoft/FreeHand/blob/main/README.es.md) ·
[Documentación oficial](https://microsoft.github.io/FreeHand/) ·
[Todas las ramas](https://github.com/REDNIGHT/FreeHand/branches/all) · [Licencia MIT](LICENSE)

<details>
<summary>Cómo ejecutar los benchmarks</summary>

**Para evaluar Freehand, usa su entorno de ejecución sin interfaz (headless).** Usa el mismo bucle del agente y el mismo
prompt base del sistema que la versión interactiva, pero no pide al modelo que describa los comandos al usuario.
Los avisos de progreso y las sugerencias de seguimiento están desactivados de forma predeterminada.

- **Benchmarks basados en Harbor:** Usa el [adaptador de Harbor](docs/benchmarks.md#using-harbor) integrado.
- **Otros marcos de evaluación:** Ejecuta el [runtime de Freehand](src/freehand/runtime/) directamente en el entorno de
  la tarea. Para la API Responses predeterminada solo necesitas Python 3.9 o posterior y su biblioteca estándar.
- **Automatización sencilla:** Usa `freehand -p` para ejecutar tareas sin interacción con tu configuración local.

Consulta [Ejecución de benchmarks](docs/benchmarks.md) para obtener instrucciones de instalación y configuración.

</details>
