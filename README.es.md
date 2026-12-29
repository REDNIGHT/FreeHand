[English](README.md) · [简体中文](README.zh-CN.md) · [日本語](README.ja.md) ·
[한국어](README.ko.md) · [Français](README.fr.md) · **Español**

[Cómo ejecutar esta versión](#cómo-ejecutar-esta-versión) ·
[Código fuente](https://github.com/REDNIGHT/FreeHand/tree/local-dev) ·
[Microsoft Freehand](https://github.com/microsoft/FreeHand)

# Freehand · Edición REDNIGHT

Trabaja en árboles de Git o copias Mercurial Share independientes. Pon en cola los pasos que dependan unos de otros
o coordina varias revisiones en paralelo con `/dispatch`. Comparte las convenciones del proyecto y cita una zona
concreta de una imagen o un fotograma de una animación.

Esta edición comunitaria de Microsoft Freehand no es una versión oficial de Microsoft.

[Flujos y reparto de tareas](#07-flujos-y-tareas) ·
[Memoria y habilidades](#08-memoria-y-habilidades) ·
[Citar imágenes](#09-citas-de-texto-e-imágenes) ·
[Lista de funciones (en chino)](docs/local-features.md)

> **La rama predeterminada es `local-dev`.** Clona este repositorio para obtener la edición REDNIGHT.

![Árbol de conversaciones, cronología y diagrama SVG de un fallo de caché](docs/assets/rednight/conversations-en.png)

## Novedades de esta edición

| Función | Qué puedes hacer |
| --- | --- |
| [01 Árbol de conversaciones](#01-árbol-de-conversaciones) | Agrupar tareas y citar otra conversación |
| [02 Historial y cronología](#02-historial-y-cronología) | Consultar los últimos 64 turnos y revisar la limpieza |
| [03 Directorios de trabajo](#03-directorios-de-trabajo) | Elegir árbol, prefijo y destino de fusión |
| [04 Git y Mercurial](#04-git-y-mercurial) | Cambiar de rama o marcador de Hg y consultar el historial |
| [05 Tareas programadas](#05-tareas-programadas) | Reanudar tras una espera o a una hora determinada |
| [06 Vista previa de SVG](#06-vista-previa-de-svg) | Ampliar diagramas, ver el código fuente y descargar el original |
| [07 Flujos y tareas](#07-flujos-y-tareas) | Ejecutar tareas en orden o coordinar conversaciones en paralelo |
| [08 Memoria y habilidades](#08-memoria-y-habilidades) | Compartir notas por ámbito y elegir habilidades con `//` |
| [09 Citas de texto e imágenes](#09-citas-de-texto-e-imágenes) | Citar un fragmento, una zona o un fotograma en pausa |

## 01 Árbol de conversaciones

**Organiza las tareas en la barra lateral y arrastra una conversación al cuadro de texto para citarla.**

<table>
<tr>
<td width="30%" valign="top"><img src="docs/assets/rednight/tree-en.png" alt="Dos árboles de conversación"></td>
<td valign="top">

Alterna entre las vistas de lista (List) y árbol (Tree). En el ejemplo, la conversación sobre distribución de imágenes
(*Image delivery*) agrupa otras tres: *Request path*, *Cache policy* y *WebP and AVIF*. A su vez, *Stale responses*
se encuentra bajo *Cache policy*.

Arrastra los proyectos para reordenarlos y las conversaciones para cambiar su posición en el árbol. Freehand recuerda
qué grupos has contraído. Arrastra *Cache policy* al cuadro de texto de *Request path* para hacer referencia a esa
conversación en tu próximo mensaje sin copiar todo el historial.

![Referencia a Cache policy en el cuadro de texto](docs/assets/rednight/reference-en.png)

</td>
</tr>
</table>

En Ajustes → Apariencia puedes configurar el ancho de los mensajes y del cuadro de texto. Este crece al escribir.
Debajo puedes elegir el modelo y el nivel de razonamiento.

**Planifica antes de editar.** Escribe [`/plan`](docs/usage.md#plan-a-task) y un objetivo, por ejemplo «Añadir
pruebas de caducidad de la caché». Envía `/plan` de nuevo para obtener un resumen sin iniciar el trabajo.

**Listas estables.** Las conversaciones, incluidas las fijadas, mantienen su posición al terminar una tarea,
marcarla como leída o editar un borrador. El árbol conserva su propia jerarquía. Desde el menú de un proyecto puedes
dejar de cargar sus conversaciones sin borrarlas ni perder los borradores. Abre un resultado de búsqueda para volver
a cargar el proyecto.

## 02 Historial y cronología

**La conversación, la cronología y la búsqueda dentro del chat abarcan los últimos 64 turnos.** Los 3 más
recientes se cargan primero. Los últimos 16 tienen un punto cada uno. Los demás se agrupan de 16 en 16. Si hay más
de 64, el reloj muestra el total y el intervalo visible. Los turnos más antiguos se conservan en el disco.

Pasa el cursor por un punto para leer la pregunta. Haz clic en el punto o en una entrada del grupo para ir a la
respuesta. Desplázate en cualquier dirección para cargar más mensajes. Las respuestas e imágenes nuevas no te
hacen perder la posición. Vuelve al último mensaje para seguir la respuesta en curso.

![Vista previa del turno 18 de 34, su respuesta y vuelta al último diagrama](docs/assets/rednight/timeline-en.gif)

**Eliminar registros es una acción aparte.** [`/trim`](docs/usage.md#trim-older-display-history) puede revisar
turnos fuera del intervalo visible. Por ejemplo, `/trim 7d` conserva como mínimo los últimos siete días. El
análisis puede enviar estadísticas y fragmentos al modelo en una solicitud que se factura por separado. Revisa la
propuesta y responde `取消裁剪` para cancelar o `确认裁剪` para eliminar definitivamente los turnos iniciales indicados y
las copias sin referencias que figuran en la lista. El contexto del modelo y los archivos originales del proyecto
se conservan.

**Marcadores y contexto.** Añade un marcador para volver a un turno. La barra inferior muestra el uso del contexto
del modelo, no el número de turnos visibles. La pestaña **Conversación** del panel derecho permite ajustar el resumen
automático solo para esa conversación. Si se conoce el tamaño de la ventana, las conversaciones nuevas usan por defecto
el 80 % convertido a tokens. También puedes indicar una cifra fija. Al cambiar de modelo, esa misma cifra puede
representar otro porcentaje.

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

## 03 Directorios de trabajo

**Cambia de directorio sin empezar otra conversación.** Por ejemplo, puedes ajustar la caché en `cache-policy` desde
una conversación y probar la conversión de imágenes en `image-formats` desde otra. Cada copia de trabajo tiene sus
propios archivos.

- Crea un árbol de trabajo de Git (*worktree*) o una copia compartida de Mercurial (*Share*). Crear la copia no
  traslada la conversación a ella.
- Cambia a otra copia de trabajo del mismo repositorio sin perder el historial de la conversación.
- Usa `git worktree list` para ver las copias de Git o `hg root` para ubicar la copia actual de Mercurial.

<img src="docs/assets/rednight/worktrees-en.png" width="480" alt="Árboles de trabajo de Git y botones para cambiar">

**Antes del primer envío**, elige un árbol existente o crea uno. Escribe el prefijo `feature` y el nombre `cache`
por separado o pega `feature/cache`. Freehand verifica la copia de trabajo en el momento del envío. El nuevo árbol
parte de un commit y no incluye cambios sin confirmar. Elegir un destino no cambia de rama ni inicia la fusión.

**Comprueba la rama.** Un triángulo amarillo indica que la rama activa no coincide con la elegida para la conversación.
Puedes volver a la rama elegida o adoptar la actual sin cambiar los archivos. En ambos casos se conserva el borrador.

**Para delegar la implementación**, usa [`/worktree`](docs/usage.md#hand-off-a-task) desde una copia de confianza.
De forma predeterminada, una conversación hija recibe las instrucciones en su propio árbol de Git o Hg Share.
No copia el historial ni fusiona o envía cambios al repositorio remoto automáticamente.

## 04 Git y Mercurial

**Cambio rápido.** Haz clic en la rama bajo el cuadro de texto para buscar ramas de Git. En Mercurial, el mismo
buscador incluye ramas con nombre y marcadores, cada uno con su propio icono. A la izquierda, Git está en `main`.
A la derecha, Hg está en `default` con el marcador activo `image-formats`.

![A la izquierda, ramas de Git. A la derecha, ramas y marcadores de Hg](docs/assets/rednight/picker-en.png)

### Panel derecho

**Los dos paneles tienen cinco pestañas: cambios, historial, ramas, repositorios remotos y árboles de trabajo.**
Instala `git` o `hg` según el repositorio que utilices.

| Git · ramas y fusiones | Mercurial · marcadores y ramas con nombre |
| --- | --- |
| ![Ramas de Git](docs/assets/rednight/git-en.png) | ![Marcadores y ramas de Hg](docs/assets/rednight/hg-en.png) |

Las acciones disponibles dependen del tipo de repositorio. Puedes revisar las diferencias y el historial, cambiar de
rama o gestionar los marcadores y las ramas con nombre de Mercurial. Freehand también detecta las copias Hg Share que
ya existen. Cambiar de rama en el mismo directorio no equivale a mover la conversación a otra copia de trabajo.

El directorio actual aparece primero y los demás se ordenan por actividad reciente. Haz clic en el nombre de una
conversación para abrirla. Las fechas de las ramas y los marcadores corresponden al commit, no al último cambio de
rama.

**Elige la dirección de la fusión.** Incorpora la rama principal a la actual o integra los cambios verificados en
la principal. Si solo quieres una dirección, especifícala. Por ejemplo:
`/merge Incorpora main a la rama actual. No modifiques main ni hagas push.`

## 05 Tareas programadas

**Retoma la misma conversación más adelante.** Por ejemplo, pide que se revise el informe de una prueba de carga
dentro de 30 minutos o que se resuman los cambios mañana a las 9 de la mañana.

En un proyecto marcado como de confianza, abre el editor de tareas y escribe el mensaje que se enviará al reanudar
la conversación. Cada conversación admite un solo plan.

- **Tras un intervalo o a una hora concreta:** se conservan el historial, el modelo y la copia de trabajo. De forma
  predeterminada, se omite esa ejecución si la conversación está ocupada.
- **Seguimiento a cargo de la IA:** si lo autorizas, el modelo puede programar la siguiente ejecución, pausar el plan
  o darlo por terminado.

<img src="docs/assets/rednight/schedule-en.png" width="500" alt="Mensaje de reanudación, condición y permisos">

> **Las tareas usan los permisos de la conversación y actúan directamente en el directorio de trabajo.**
> El servicio local debe estar en ejecución.
> La ejecución sin supervisión solo se autoriza al pulsar **Save and enable** (guardar y activar). Las llamadas
> programadas al modelo pueden tener coste y no tienen un límite diario específico. Si cambias de árbol de
> trabajo, el plan se pausa.
> [Guía de programación de tareas en chino](https://github.com/REDNIGHT/FreeHand/blob/local-dev/docs/scheduler.zh-CN.md)

## 06 Vista previa de SVG

**Consulta los diagramas en la respuesta sin convertirlos en mapas de bits.** Las dos capturas muestran la misma
respuesta en Markdown y el mismo archivo SVG local.

| Proyecto original `31462c9` · solo la ruta | Edición REDNIGHT · diagrama integrado |
| --- | --- |
| ![Ruta del archivo](docs/assets/rednight/before-en.png) | ![Diagrama integrado](docs/assets/rednight/after-en.png) |

Haz clic en una miniatura o en un enlace a un archivo local para ampliar, reducir o desplazar el diagrama o para
ajustarlo a la ventana. Elige un fondo automático, blanco, oscuro o de damero. Puedes ver y copiar el código fuente,
copiar la imagen como PNG o guardar el SVG original.

<details>
<summary>Ver la captura del visor de SVG</summary>

![Visor de SVG con selector de fondo y opción de mostrar el código fuente](docs/assets/rednight/viewer-en.png)

</details>

La vista previa admite archivos SVG estáticos compatibles de hasta 2 MB y no cambia los formatos de imagen que acepta
el modelo. La [PR n.º 758](https://github.com/microsoft/FreeHand/pull/758) propone incorporar al proyecto original
una versión más limitada de esta función.

## 07 Flujos y tareas

**Si importa el orden**, en **Waterfall** vincula un flujo a un árbol de trabajo. Prepara las conversaciones y
ponlas en cola, por ejemplo, primero la medición de referencia y después la prueba de carga. Inicia el flujo para
procesar la cola. Si el árbol o la rama no coinciden, se detiene sin saltarse la tarea. Actualizar el panel no
inicia la siguiente tarea.

**Para trabajar en paralelo**, prueba `/dispatch Revisa en paralelo la caducidad de la caché y la alternativa JPEG.`
El panel de la conversación principal indica el tiempo transcurrido y el último estado de cada miembro. Pulsa un
nombre para abrir su conversación. Al finalizar el turno principal, se deja de supervisar el trabajo sin detener las
tareas iniciadas. Que una conversación esté inactiva no significa que el resultado esté validado.

![Tres colas de trabajo y el seguimiento de tres revisiones en paralelo](docs/assets/rednight/workflow-en.png)

Empieza un mensaje con `/wait` y añade referencias del mismo proyecto para esperar a que estén libres tanto la
conversación actual como las referenciadas. Revisa las tareas guardadas en `.tasks/` en el panel de tareas.
La ejecución requiere confirmación.

## 08 Memoria y habilidades

Activa la memoria del proyecto para compartir convenciones, la del flujo para sus criterios de aceptación o el modo
**Bot** para asignar responsabilidades y notas a una sola conversación. Los cambios se aplican a partir del siguiente
turno. Si pides a la IA que organice la memoria del Bot, puedes revisar y editar la propuesta antes de aceptarla.

<img src="docs/assets/rednight/memory-en.png" width="534" alt="Memoria del proyecto con un comando y una habilidad">

Escribe `/` para completar comandos y habilidades locales. En Ajustes, añade y activa una biblioteca pública de
GitHub de confianza. Escribe `//` para elegir una habilidad. Las opciones, como `//web-design`, dependen de las
bibliotecas activas.

## 09 Citas de texto e imágenes

Selecciona texto o imágenes en la conversación y pulsa **Espacio** o usa el menú contextual. Para señalar un detalle,
abre la imagen y arrastra con el botón central o con **Alt** (**Opción** en Mac) y el botón izquierdo. Al pulsar
**Espacio** se insertan la ruta y las coordenadas en píxeles originales, sin adjuntar un recorte.

![Caída de aciertos de caché seleccionada en el segundo fotograma, a 1,250 s](docs/assets/rednight/region-en.png)

En navegadores compatibles, pausa un GIF, WebP animado o APNG y busca el fotograma que te interesa. La cita incluye
el instante y el número de fotograma. Si la conversación guardó la imagen de la respuesta, la cita apunta a esa
versión aunque otro archivo ocupe después la ruta original.

## Fiabilidad y gestión de recursos

- **Integridad de las llamadas a herramientas.** Al editar una conversación de OpenAI Responses o volver a un punto
  anterior, Freehand comprueba que cada llamada tenga su resultado y viceversa. Rechaza los cambios que romperían
  esas parejas y hace una copia de seguridad de los registros dañados en vez de volver a ejecutar las herramientas.
  Así se evitan los errores HTTP 400 repetidos por resultados sin una llamada correspondiente.
- **Índice del historial.** Se reutiliza un índice incremental en disco y se libera la memoria al terminar cada
  solicitud. La salida de las herramientas se carga por bloques al desplegarla sin acortar el contexto del modelo.
- **Deshacer y recuperar espacio.** Retrocede solo en la conversación o revisa primero los archivos afectados.
  Las instantáneas excluyen archivos de más de 10 MiB y descargas parciales. `freehand gc --snapshots` solo muestra
  qué se puede limpiar. Añade `--yes` para recuperar espacio sin caducar los puntos todavía en uso.
  [Deshacer y limpiar](docs/usage.md#undo)
- **Borradores.** Se conservan los últimos 40 borradores de texto editados. Los adjuntos del primer mensaje se pueden
  recuperar hasta que el servicio confirme el envío. Los comandos de shell que no se inician vuelven a su conversación
  sin sobrescribir borradores más recientes.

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

**[Windows nativo](docs/windows.md) (versión preliminar 0.2.1):** instala Git for Windows y uv. Para usar REDNIGHT,
ejecuta `.\install.ps1` en PowerShell desde la raíz de este repositorio y comprueba Git Bash con `freehand doctor`.
`uv tool install --python 3.12 freehand-ai` instala la versión de Microsoft, **no** la de REDNIGHT.

La web y la aplicación de escritorio ofrecen [16 idiomas](docs/workbench.md#interface-languages).
En **Ajustes → General**, los avisos de progreso, las preguntas del modelo y las sugerencias para la próxima pregunta
se aplican a todas las conversaciones desde el turno siguiente sin cambiar el resumen automático de cada una.

En Windows, cerrar la ventana oculta la aplicación en la bandeja del sistema si está disponible. **Ctrl+Q** comprueba
que no queden tareas ni terminales integrados en ejecución, guarda los borradores y cierra la aplicación y el servicio
local. [Guía de Windows](docs/windows.md)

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
