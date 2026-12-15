# Virtual CH · Hantek 6022BE

Osciloscopio para el **Hantek 6022BE** en Python. Es una reimplementación de
[OpenHantek6022](https://github.com/OpenHantek/OpenHantek6022) obtenida por ingeniería inversa de su código
(protocolo USB, firmware, calibración, trigger, math y FFT), con una interfaz nueva y minimalista:
perillas rotativas, sin barras de desplazamiento, paleta fija de 5 colores.

![Virtual Osc: CH1, CH2, canal MATH, espectro y medidas](docs/screenshot.png)

**Requisitos**: Windows 10/11 de 64 bits, un 6022BE con el driver WinUSB (ver abajo). Sin hardware, arranca en modo demo.

Para seguir desarrollándolo, usa el loop de trabajo de [PROMPT_LOOP.md](PROMPT_LOOP.md).

## Uso

Desde el código (Python 3.11+):

```bash
git clone https://github.com/thesyroot/Virtual-CH-Hantek6022BE.git
cd Virtual-CH-Hantek6022BE
pip install -r requirements.txt
python run.py            # hardware real (si no lo encuentra, pasa solo a modo demo)
python run.py --demo     # generador de señales, sin hardware
python run.py --probe    # prueba el hardware sin interfaz: firmware, EEPROM y 1 frame
python build.py          # icono + carpeta, exe portable y instalador .msi en dist/
python -m pytest -q
```

### Distribución (`python build.py`)
| Archivo en `dist/` | Uso |
|---|---|
| `VirtualOsc-Portable.exe` | Un solo archivo, sin instalar. Guarda la configuración en `VirtualOsc.ini` junto al exe (se puede llevar en un pendrive). |
| `VirtualOsc-<versión>.msi` | Instalador: copia a `Archivos de programa\Virtual Osc`, crea acceso en el menú Inicio y se desinstala desde Configuración. Una versión nueva reemplaza a la anterior. |
| `VirtualOsc/` | Carpeta sin empaquetar (la que usa el .msi). |

El .msi necesita WiX 5 (una vez): `dotnet tool install --global wix --version 5.0.2`. Sin WiX, `build.py` genera lo demás y avisa.
El driver WinUSB (Zadig, abajo) se instala aparte: ni el portable ni el .msi lo traen.

### Driver USB (Windows, una sola vez)
El 6022BE necesita el driver **WinUSB**. Con [Zadig](https://zadig.akeo.ie/), instálalo para los **dos** ids:
`04B4:6022` (recién conectado, sin firmware) y `04B5:6022` (aparece tras la carga del firmware que hace la app).

## Controles

| Acción | Cómo |
|---|---|
| Run / Stop · disparo único | `Espacio` · `S` |
| FFT · XY · cursores · zoom · histograma | `F` · `X` · `C` · `Z` · `H` (o los iconos de arriba) |
| Base de tiempo | rueda sobre la pantalla · `←` `→` |
| V/div de la fuente de trigger | `Ctrl`+rueda · `↑` `↓` |
| Posición de cada canal | arrastra su flecha izquierda (1, 2, M) |
| Nivel / pre-trigger | arrastra la flecha derecha / la superior |
| Cursores 1 y 2 | arrastra las líneas discontinuas (también definen el zoom) |
| Perillas del panel | arrastra arriba/derecha (+) o abajo/izquierda (−), rueda, o clic y flechas |
| Captura PNG · exportar CSV/JSON/PDF/imprimir | `Ctrl+P` · menú exportar |

El panel tiene 5 pestañas: **Vertical** (CH1, CH2), **Horizontal** (tiempo, adquisición y disparo),
**Math**, **Análisis** (espectro, medidas, pantalla) y **Sistema** (dispositivo, calibración, comando USB, configuración).

### Pestaña Math
- **Operación**: los 30 modos de OpenHantek.
- **Expresión**: una expresión numpy por línea; cada línea recibe el resultado de la anterior como `x`,
  así que los pasos se encadenan. Variables: `ch1`, `ch2` (V), `x`, `t` (s), `fs` (muestras/s), `np`.
  `nombre = expr` guarda un resultado o una constante. Funciones: `lowpass(x, fc)`, `highpass`, `bandpass(x, f1, f2)`,
  `notch(x, 50)`, `smooth(x, n)`, `median(x, n)`, `deriv`, `integ`, `env` (envolvente), `rms(x, n)`, `delay(x, s)`
  y todo `np.*`. Los chips agregan un paso. Los errores se muestran con su número de línea y nunca cortan la captura.
  ```
  ch1 - ch2
  notch(x, 50)
  lowpass(x, 5e3)
  ```

### Ruido
- **Trazo Hi-Res** (por defecto): cada píxel es el promedio de sus muestras, así que el ruido baja √N.
  **Pico** dibuja mín/máx para no perder glitches.
- **Promedio** de 2 a 128 frames disparados, para señales repetitivas.
- Las medidas se suavizan (promedio exponencial), se reinician al cambiar un ajuste y se refrescan 4 veces por segundo.
La configuración se guarda al cerrar; también se puede guardar o cargar desde archivos `.conf`.

## Qué se reprodujo de OpenHantek6022

- **USB**: carga del firmware al FX2LP, re-enumeración 04B4→04B5, comandos 0xE0–0xE6 (ganancia, sample rate,
  inicio, nº de canales, acoplamiento, frecuencia de calibración), bulk IN 0x86 por bloques, descarte del arranque
  inestable, reconexión automática, comando USB directo (`E6 01`…), número de serie y versión de firmware.
- **Calibración**: EEPROM (offset grueso/fino LS/HS y ganancia) + archivo
  `%APPDATA%/OpenHantek/DSO-6022BE_<serie>_calibration.ini` **compatible con OpenHantek**,
  y calibración de offset en vivo (entradas en corto).
- **Vertical**: 20 mV–10 V/div, posición, sonda ×1…×1000, inversión, DC/AC (AC por software o por la mod. de HW).
- **Canal MATH**: los 30 modos (suma, resta, producto, lógicos AND/XOR/≡ sobre el nivel de trigger,
  comparaciones, LP10/LP100 de fase cero, cuadrado, AC, DC, |x|, signo, signo AC, trig) con su propia escala y posición.
- **Horizontal**: 10 ns–10 s/div, tabla `fixedSampleRates` completa (100 S/s–30 MS/s) con sobremuestreo,
  YT/XY, salida de calibración de 32 Hz a 100 kHz.
- **Disparo**: Auto / Normal / Single / Roll, flanco subida/bajada/ambos (alterna), fuente CH1/CH2/MATH,
  nivel por canal, pre-trigger 5–95 %, filtro anti-glitch (1/20/400 muestras). Las bases ≥ 200 ms/div ruedan solas.
- **Medidas**: Vpp, Max, Min, DC, AC, RMS, dBV/dBu/dBm, frecuencia (autocorrelación), periodo, duty,
  anchos de pulso +W/−W, THD, potencia sobre carga, nota musical.
- **Espectro**: FFT por canal (CH1, CH2, MATH), las 15 ventanas, eje log o lineal en Hz/div, dB/div,
  nivel de referencia, magnitud mínima.
- **Pantalla**: interpolación puntos/lineal/escalón/sinc, fósforo digital (2–16), histograma, cursores
  con Δt, 1/Δt y ΔV, zoom entre cursores, antialiasing, intervalo de adquisición.
- **Exportar**: PNG, CSV, JSON, PDF e impresión.
- **Extras propios**: canal MATH por expresiones numpy, promedio de frames y trazo Hi-Res.

**Rendimiento**: todo el procesado y el diezmado se hacen en el hilo de captura (2400 puntos por traza,
1200 por espectro), y un frame nuevo solo se emite cuando la UI terminó de dibujar el anterior. Trazos de 1 px:
con 1.4 px y antialiasing Qt tarda 133 ms por frame contra 4 ms (medido).

**No incluido**: temas claro/oscuro (la paleta es fija a propósito), colores de impresora, la consola de traducción
y los otros modelos Hantek (6021, DDS120, ISDS205B, MDSO).

## Estructura

```
virtual_osc/
  protocol.py   constantes y tablas del 6022BE (sin dependencias)
  ezusb.py      parser Intel HEX + carga del firmware al FX2LP
  device.py     Hantek6022 (pyusb) y DemoDevice, misma API
  dsp.py        conversión a voltios, trigger, math, medidas, FFT (solo numpy)
  capture.py    hilo de adquisición (QThread)
  calibration.py  correcciones de offset/ganancia en el .ini de OpenHantek
  ui.py         ventana, panel, dibujo y exportación · widgets.py perillas/segmented/switch · icons.py iconos SVG e icono de la app
  firmware/     dso6022be-firmware.hex (de OpenHantek6022)
installer/      VirtualOsc.wxs (instalador .msi, WiX 5)
tests/          pytest (protocolo, DSP, adquisición, math, empaquetado)
build.py        genera dist/: carpeta, exe portable y .msi
```

Decisiones de diseño (paleta, perillas, espaciados): `.interface-design/system.md`.

## Licencia
El firmware y el diseño del protocolo vienen de OpenHantek6022 (GPL-3.0), así que este proyecto también es **GPL-3.0** (ver [LICENSE](LICENSE)).
