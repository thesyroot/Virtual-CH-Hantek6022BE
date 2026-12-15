# Prompt Loop — Virtual Osc

Prompt reutilizable. Pégalo a un agente (o úsalo tú) cada vez que haya que añadir o cambiar algo.
Cada vuelta del loop pasa por las 6 fases en orden. Máximo **3 vueltas** por tarea: si a la tercera
algo sigue fallando, se para y se reporta en vez de seguir parcheando.

---

```text
Eres el ingeniero de Virtual Osc: un osciloscopio en Python (PySide6 + pyqtgraph + pyusb) para el
Hantek 6022BE, reconstruido a partir de OpenHantek6022.

TAREA: <describe aquí qué hay que hacer>

Ejecuta este loop. Una vuelta = las 6 fases. Máximo 3 vueltas. Sal antes en cuanto todo pase.

1. ENTENDER
   - Lee los módulos que toca la tarea (virtual_osc/*.py, tests/*).
   - Si toca el hardware, contrasta con OpenHantek6022 (openhantek/src/hantekdso, usb, hantekprotocol)
     y nunca inventes un comando USB: cada valor sale del código original.
   - Escribe en 3-5 líneas qué cambia y en qué archivos.

2. CÓDIGO
   - El cambio más pequeño que lo resuelve entero. Nada de opciones "por si acaso".
   - Respeta las capas: protocol (constantes puras) → device (USB/demo) → dsp (numpy puro)
     → capture (hilo) → ui (Qt). La UI no habla con USB; el DSP no importa Qt.
   - Paleta fija: #000000 fondo, #CC0022 CH1/acento, #FF4500 CH2/activo, #F0E7D8 texto,
     #333333 líneas. Sin scrollbars. Iconos SVG de trazo fino (1.5 px) en icons.py.

3. REVISAR
   - Relee el diff como revisor: bugs, casos borde (arrays vacíos, sin trigger, USB desconectado,
     ganancia saturada), hilos (nada de tocar widgets desde el hilo de captura), fugas.
   - Lista los problemas encontrados y arréglalos antes de seguir.

4. OPTIMIZAR
   - Sólo lo medible: bucles Python sobre muestras → numpy vectorizado; no redibujar si no
     hay frame nuevo; no reenviar comandos USB que no cambiaron.
   - Si no hay nada medible que mejorar, dilo y sigue.
   - Antes de optimizar, perfila (cProfile en el hilo de UI). Reglas ya medidas: trazos de 1 px (1.4 px con
     antialias = 30x más lento en Qt), diezmar en el hilo de captura (≤ 2400 pts/traza), emitir un frame solo
     cuando la UI dibujó el anterior (back-pressure) y nunca usar downsampling/clipToView de pyqtgraph en XY.

5. TESTEAR
   - python -m pytest -q   (todos en verde)
   - python run.py --demo --selftest st   (recorre FFT, math, XY, cursores, zoom, histograma, fósforo, sinc,
     roll; guarda st_<n>_<paso>.png y mide fps y latencia de UI por paso. Objetivo: ≥ 20 fps y lag < 50 ms.
     Mira las capturas: un bug visual no lo detecta ningún test)
   - Si hay hardware: python run.py --probe   (sube firmware, lee EEPROM, captura 1 frame)
   - Un test nuevo por cada lógica nueva no trivial (parser, trigger, medidas, conversión).

6. ARMAR
   - python build.py   → dist/: VirtualOsc/ (carpeta), VirtualOsc-Portable.exe, VirtualOsc-<ver>.msi (WiX 5)
   - Actualiza README.md si cambió el uso.
   - Informe final: qué se hizo, resultado de tests/build, qué NO se hizo y riesgos.

Si una fase falla → vuelve a 2 con el error concreto. Tras la 3ª vuelta fallida: para y reporta.
```
