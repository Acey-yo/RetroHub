#!/usr/bin/env bash
# Baut ein komplettes Flash-Abbild für ein Board:  ./ci-build.sh olimex-poe|wt32-eth01
# (ESP-IDF 5.4 muss aktiv sein, ./setup.sh vorher ausgeführt)
set -euo pipefail
cd "$(dirname "$0")"
board="${1:?Board angeben: olimex-poe, wt32-eth01 oder wifi}"
case "$board" in
  olimex-poe) echo "CONFIG_RH_NET_ETH_OLIMEX=y" > board.defaults ;;
  wt32-eth01) echo "CONFIG_RH_NET_ETH_WT32=y" > board.defaults ;;
  # WLAN: serielle Schnittstelle gehört Improv, daher Konsole aus und wenig Log-Ausgaben
  wifi)       printf 'CONFIG_RH_NET_WIFI=y\nCONFIG_BLUEPAD32_USB_CONSOLE_ENABLE=n\nCONFIG_BLUEPAD32_LOG_LEVEL_ERROR=y\nCONFIG_LOG_DEFAULT_LEVEL_WARN=y\n' > board.defaults ;;
  *) echo "Unbekanntes Board $board" >&2; exit 1 ;;
esac
rm -rf build sdkconfig
idf.py -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;board.defaults" set-target esp32
idf.py -D SDKCONFIG_DEFAULTS="sdkconfig.defaults;board.defaults" build
(cd build && esptool.py --chip esp32 merge_bin -o "../retrohub-esp32-$board.bin" \
  --flash_mode dio --flash_size 4MB @flash_args)
# Einzelteile: Flash-Seite schreibt nur diese (NVS mit WLAN und Kopplungen bleibt erhalten),
# die App allein ist das Abbild für Updates übers Netzwerk
cp build/bootloader/bootloader.bin "retrohub-esp32-$board-bootloader.bin"
cp build/partition_table/partition-table.bin "retrohub-esp32-$board-partitions.bin"
cp build/ota_data_initial.bin "retrohub-esp32-$board-otadata.bin"
cp build/retrohub_bt_receiver.bin "retrohub-esp32-$board-app.bin"
echo "Fertig: firmware/retrohub-esp32-$board*.bin"
