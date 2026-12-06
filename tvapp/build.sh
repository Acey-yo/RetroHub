#!/usr/bin/env bash
# Baut die RetroHub-App für Fire TV: Moonlight (GPLv3) + RetroHub-Startseite als Variante "retrohub".
# Ergebnis: tvapp/out/retrohub-tv.apk
# Voraussetzungen: git, Python 3, JDK 17+, Android SDK (ANDROID_HOME); NDK lädt Gradle selbst.
set -euo pipefail
cd "$(dirname "$0")"
HERE="$PWD"
ML_VERSION="$(tr -d '[:space:]' < MOONLIGHT_VERSION)"
RH_VERSION="$(tr -d '[:space:]' < ../VERSION)"
WORK="$HERE/build/moonlight"

if [ -d "$WORK/.git" ] && [ "$(git -C "$WORK" describe --tags --exact-match 2>/dev/null || true)" = "$ML_VERSION" ]; then
  echo "==> Moonlight $ML_VERSION vorhanden, setze Änderungen zurück"
  git -C "$WORK" checkout -- .
  git -C "$WORK" clean -fdq app/src/retrohub app/src/testRetrohub || true
else
  echo "==> Lade Moonlight $ML_VERSION"
  rm -rf "$WORK"
  git clone --quiet --depth 1 --branch "$ML_VERSION" --recurse-submodules --shallow-submodules \
    https://github.com/moonlight-stream/moonlight-android.git "$WORK"
fi

echo "==> RetroHub-Variante einbauen"
rm -rf "$WORK/app/src/retrohub" "$WORK/app/src/testRetrohub"
cp -r "$HERE/src" "$WORK/app/src/retrohub"
cp -r "$HERE/test" "$WORK/app/src/testRetrohub"
cp "$HERE/retrohub.keystore" "$WORK/app/retrohub.keystore"
python3 "$HERE/patch_moonlight.py" "$WORK" "$RH_VERSION" "$ML_VERSION"

if [ "${RUN_TESTS:-0}" = "1" ]; then
  echo "==> Oberflächentests (Robolectric)"
  (cd "$WORK" && ./gradlew --no-daemon --console=plain testRetrohubDebugUnitTest)
fi

echo "==> Bauen"
(cd "$WORK" && ./gradlew --no-daemon --console=plain assembleRetrohubRelease "$@")

mkdir -p "$HERE/out"
APK="$(find "$WORK/app/build/outputs/apk/retrohub/release" -name '*.apk' | head -n1)"
cp "$APK" "$HERE/out/retrohub-tv.apk"
echo "==> Fertig: tvapp/out/retrohub-tv.apk"
