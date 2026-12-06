#!/usr/bin/env bash
# Holt Bluepad32 4.2.0 inkl. BTstack, wendet die Bluepad32-Patches an und bindet BTstack
# als Komponente ein. Einmalig vor dem ersten Build ausführen (ESP-IDF 5.4 muss aktiv sein).
set -euo pipefail
cd "$(dirname "$0")"
if [ ! -d bluepad32/src/components/bluepad32 ]; then
  git clone --depth 1 --branch 4.2.0 --recurse-submodules --shallow-submodules \
    https://github.com/ricardoquesada/bluepad32.git bluepad32
fi
if [ ! -d bluepad32/src/components/btstack ]; then
  (cd bluepad32/external/btstack && git apply ../patches/*.patch)
  (cd bluepad32/external/btstack/port/esp32 && IDF_PATH=../../../../src python3 ./integrate_btstack.py >/dev/null)
fi
echo "Fertig. Weiter mit:  idf.py set-target esp32 && idf.py menuconfig && idf.py build flash monitor"
