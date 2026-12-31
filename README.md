# leeYa nativo · parche 0.1.1 (desarrollo)
Base exacta: **Zed v1.33.0, Zed-i18n v1.33.0-i18n.1**.
No es una extensión WASM, tampoco otro editor. El parche se aplica al código de Zed-i18n y requiere recompilarlo. El paquete no contiene aún un DMG compilado.

## Flujo
- Barra de voz nativa bajo la cabecera y encima del área de trabajo. Lectura/Edición activa o desactiva el seguimiento sin cambiar la pestaña.
- Barra de reproducción dentro de la distribución GPUI, inmediatamente encima de la barra de estado existente.
- Botón Audio en la barra de estado y acción **Ver → leeYa** en la barra de menús nativa para mostrar/ocultar el lector.
- Selector de voces con búsqueda por texto, actualización de catálogo, reproducción desde selección o cursor, avance y retroceso de 10 s, pausa, detención, progreso, velocidad, volumen y exportación.
- El lector toma el texto no guardado del editor. Los documentos extensos pasan por un archivo temporal privado, no por argv ni por el límite de mensajes JSON del motor.
- Los colores se resuelven desde el tema activo de Zed; no se fijan colores en la interfaz. No hay ventana externa, temporizadores de posición ni permiso de accesibilidad.
- Las marcas del audio se convierten a posiciones UTF-16 y de ahí a offsets byte del documento. En código se resalta la palabra o frase válida, y se hace scroll cuando sale de la zona visible; en una vista previa Markdown ya abierta, se sigue el bloque correspondiente. No se intenta adivinar marcas ausentes. Si se edita el documento durante la lectura, los resaltados de esa sesión dejan de aplicarse hasta iniciar una nueva.
- La modalidad Edición desactiva seguimiento; **esta primera versión no reemplaza el editor por una vista previa nueva ni implementa un editor/renderizador alternativo en la misma pestaña**. Funciona sobre el editor o la vista previa que ya proporciona Zed. Los textos de la interfaz leeYa son españoles.

## Instalación del motor (en tu Mac)
Extrae la carpeta, abre Terminal en ella y ejecuta:
```bash
bash instalar.sh motor
```
Detecta mpv, FFmpeg y FFprobe que tengas instalados (también busca las rutas conocidas de getme y la configuración anterior de la extensión). Si no los encuentra, indica las rutas:
```bash
bash instalar.sh motor --mpv "/ruta/mpv" --ffmpeg "/ruta/ffmpeg" --ffprobe "/ruta/ffprobe"
```
El motor se instala bajo `~/.leeya-native`, con su propio venv, archivos de configuración, caché y socket. No cambia la aplicación leeYa independiente ni getme. Reutiliza el motor Edge-TTS progresivo de la extensión 0.3.1. Puedes quitar la extensión de desarrollo, pero conserva las herramientas de audio hasta confirmar la nueva instalación.

## Desarrollo local en Fedora

En Fedora descarga el repositorio y ejecuta, como usuario normal:

```bash
git clone https://github.com/devMod3/leeYa-Zed-i18n.git ~/leeYa-Zed-i18n
cd ~/leeYa-Zed-i18n
bash desarrollo-fedora.sh
```

El script instala las dependencias de Fedora que falten, prepara las fuentes localizadas y aplica el parche, usa Cargo en modo de desarrollo incremental, sin símbolos de depuración para ahorrar espacio, y abre una copia aislada. No sustituye Zed-i18n ni su configuración. La primera compilación sigue siendo completa; las siguientes reutilizan `compilacion/fedora/target`. No ejecutar con sudo ni borrar la caché. El motor se instala en `~/.leeya-native` y se actualiza sin recompilar Rust.

Para continuar después de un cambio:

```bash
git pull --ff-only
bash desarrollo-fedora.sh
```

Opciones: `preparar` (solo dependencias y código), `comprobar` (tipos Rust), `compilar` (sin abrir), `motor` (solo motor de audio), `ayuda`. Los registros están en `compilacion/fedora/`. Si necesitas otro disco, fija `LEEYA_FEDORA_HOME` siempre al mismo directorio. La compilación local de Fedora aún debe validarse en un equipo con Fedora y sus dependencias.

## Compilar en macOS
**El empaquetador oficial de Zed 1.33.0 exige SDK macOS 26 o superior.** Ventura 13 no dispone normalmente de dicho SDK mediante sus Xcode compatibles. No alteres tu SDK, OS o instalación existente con el fin de forzar la compilación. Una Mac moderna con SDK compatible o el workflow incluido puede generar el binario Intel.

En otra Mac que tenga SDK 26, Git, uv, Rustup y Node:
```bash
bash compilar.sh compilar x86_64
```
Para preparar las fuentes sin compilar (requiere Git, uv y red):
```bash
bash compilar.sh preparar x86_64
```
El script clona las versiones fijadas en la carpeta propia `compilacion/`, genera los 15 locales, aplica el parche y luego los ajustes oficiales de distribución. Nunca reescribe una instalación del usuario. La compilación puede consumir mucho tiempo y espacio (decenas de GB); el log queda en `compilacion/compilacion.log`. El DMG queda en `dist/` si la compilación concluye correctamente.

### Compilación remota con GitHub Actions
El directorio incluye `.github/workflows/compilar-macos.yml`, configurado para un runner macOS 26 Intel y seleccionando automáticamente un Xcode con SDK compatible. Si prefieres esta opción, coloca el **contenido de esta carpeta**, incluyendo `.github`, en un repositorio que controles. En la pestaña Actions ejecuta manualmente el workflow «Compilar leeYa nativo para Zed-i18n (Mac Intel)». No se publica nada de forma automática. Descarga el artefacto cuando termine. Los runners de macOS pueden consumir los minutos de tu cuenta; verifica las condiciones de tu plan antes de ejecutarlo. Si el runner cambia de SDK o falla la compilación, revisa el registro: no se genera un binario ficticio ni se instala un archivo incompleto.

## Probar sin reemplazar el Zed que ya tienes
Una vez tengas el DMG real de la compilación:
```bash
bash instalar.sh prueba "/ruta/al/zed-i18n-macos-x86_64.dmg"
bash instalar.sh abrir
```
Se verifica la arquitectura, presencia de la acción y firma de código (el build local usa firma ad hoc, no notarización de Apple). Se copia exclusivamente a `~/Applications/Zed-i18n-leeYa-prueba.app`, **no se instala encima de Zed-i18n existente**. La prueba arranca con `--user-data-dir ~/.leeya-native/zed-test` para separar la base de datos y extensiones. Algunas preferencias globales del sistema pueden seguir siendo compartidas; no se editan automáticamente tus archivos de ajustes o atajos. El instalador no elimina cuarentena ni cambia Gatekeeper.

Con un documento abierto pulsa el icono de audio en la barra de estado o selecciona **Ver → leeYa** en el menú nativo. También puedes usar Comando+Mayús+P y busca «leeya: toggle reader». Para asignar atajos utiliza el editor de keymap de Zed o estas acciones (no se instala ningún keymap):
- `leeya::ToggleReader`
- `leeya::ReadSelection`
- `leeya::ReadDocument`
- `leeya::PlayPause`
- `leeya::StopReading`
- `leeya::BackTen`
- `leeya::ForwardTen`
- `leeya::ExportAudio`

### Actualización y reversión
El parche se fija a estas versiones. No se activa actualización automática de Zed-i18n en la copia parcheada, porque una actualización sin el parche perdería leeYa. Para otra revisión, conserva el parche y compila sobre el código exacto compatible; si cambia el hash del parche, utiliza una carpeta nueva con `LEEYA_BUILD_HOME="/ruta/nueva" bash compilar.sh compilar x86_64`.
Para volver a tu Zed anterior, cierra la copia de prueba y abre tu aplicación original. Puedes trasladar la copia de prueba a la Papelera; no es necesario restablecer el editor original.

## Validaciones realizadas
- Aplicación correcta del parche sobre el checkout v1.33.0 con la localización universal real de Zed-i18n: 15 locales y 9952 ocurrencias.
- Preparación posterior del parche oficial de distribución y del empaquetador macOS.
- Análisis sintáctico Rust (Tree-sitter), comprobación git diff y scripts bash/Python.
- Seis pruebas del motor ejecutadas con doble de prueba del reproductor: Unicode, offsets Markdown, marcas repetidas y transformadas, ausencia de coincidencias, documento de más de 2 MiB y rechazo de rutas fuera del directorio privado.
- **No se ha realizado cargo check completo, compilación Rust, ejecución gráfica ni prueba de audio real en macOS.** Es una entrega de código y flujo de compilación, no un binario validado. Puede requerir correcciones de tipos, API o compatibilidad del SDK en la primera compilación. No instalar en lugar del Zed original hasta validar.
- El parche gráfico está diseñado para macOS y Unix. El flujo de empaquetado entregado es macOS Intel; Fedora necesitará su compilación Linux, no el DMG.

El código se integra con componentes Zed bajo sus términos de licencia. Véase COPYING-GPL-3.0.
