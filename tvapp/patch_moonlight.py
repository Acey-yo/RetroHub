#!/usr/bin/env python3
"""Moonlight um die Produkt-Variante "retrohub" erweitern.

Aufruf: patch_moonlight.py <moonlight-checkout> <retrohub-version> <moonlight-version>

Die Variante bekommt eigenen Code und eigene Ressourcen (app/src/retrohub, kopiert build.sh),
eine eigene App-ID (de.retrohub.tv) und eine feste Signatur, damit Updates ohne Deinstallation
klappen. Moonlights eigene Varianten bleiben unverändert.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

MARK = "// RETROHUB-PATCH"


def version_code(version: str) -> int:
    parts = [int(p) for p in re.findall(r"\d+", version)[:3]] + [0, 0, 0]
    return parts[0] * 10000 + parts[1] * 100 + parts[2]


def main() -> int:
    root = Path(sys.argv[1])
    rh_version = sys.argv[2].strip()
    ml_version = sys.argv[3].strip().lstrip("v")
    gradle = root / "app" / "build.gradle"
    s = gradle.read_text(encoding="utf-8")
    if MARK in s:
        print("Moonlight ist schon angepasst")
        return 0

    signing = f"""
    {MARK}: feste Signatur für die RetroHub-App
    signingConfigs {{
        retrohub {{
            storeFile file(System.getenv("RETROHUB_KEYSTORE") ?: "retrohub.keystore")
            storePassword System.getenv("RETROHUB_KEYSTORE_PASSWORD") ?: "retrohub"
            keyAlias "retrohub"
            keyPassword System.getenv("RETROHUB_KEYSTORE_PASSWORD") ?: "retrohub"
        }}
    }}
"""
    signing += """
    // RETROHUB-PATCH: Oberflächentests (Robolectric) mit echten Ressourcen
    testOptions {
        unitTests {
            includeAndroidResources = true
        }
    }
"""
    s, n = re.subn(r"(android\s*\{\n)", lambda m: m.group(1) + signing, s, count=1)
    if n != 1:
        raise SystemExit("android-Block nicht gefunden")

    flavor = f"""
        {MARK}: RetroHub-Startseite mit eingebautem Moonlight
        retrohub {{
            externalNativeBuild {{
                ndkBuild {{
                    arguments "PRODUCT_FLAVOR=nonRoot"
                }}
            }}
            applicationId "de.retrohub.tv"
            dimension "root"
            minSdk 22
            versionName "{rh_version}"
            versionCode {version_code(rh_version)}
            buildConfigField "boolean", "ROOT_BUILD", "false"
            resValue "string", "rh_moonlight_version", "{ml_version}"
            ndk {{
                abiFilters "armeabi-v7a", "arm64-v8a"
            }}
            signingConfig signingConfigs.retrohub
        }}
"""
    s, n = re.subn(r"(productFlavors\s*\{\n)", lambda m: m.group(1) + flavor, s, count=1)
    if n != 1:
        raise SystemExit("productFlavors-Block nicht gefunden")

    s, n = re.subn(r"(dependencies\s*\{\n)",
                   lambda m: m.group(1) + f"    {MARK}\n    retrohubImplementation 'androidx.leanback:leanback:1.0.0'\n"
                   "    testRetrohubImplementation 'junit:junit:4.13.2'\n"
                   "    testRetrohubImplementation 'org.robolectric:robolectric:4.14.1'\n"
                   "    testRetrohubImplementation 'androidx.test:core:1.6.1'\n",
                   s, count=1)
    if n != 1:
        raise SystemExit("dependencies-Block nicht gefunden")

    # Der Release-Build hängt ".unofficial" an Moonlights App-ID; für RetroHub die eigene ID behalten
    s += f"""
{MARK}: Testfehler vollständig im Build-Protokoll zeigen
tasks.withType(Test).configureEach {{
    testLogging {{
        events "failed", "passed"
        exceptionFormat "full"
    }}
}}

{MARK}: eigene App-ID ohne Moonlight-Suffix
androidComponents {{
    onVariants(selector().all()) {{ variant ->
        if (variant.flavorName == "retrohub") {{
            variant.applicationId.set("de.retrohub.tv")
        }}
    }}
}}
"""
    gradle.write_text(s, encoding="utf-8")

    props = root / "gradle.properties"
    p = props.read_text(encoding="utf-8")
    if "android.useAndroidX" not in p:
        p = p.rstrip("\n") + "\n\n# RetroHub: Leanback-Raster (AndroidX)\nandroid.useAndroidX=true\n"
        props.write_text(p, encoding="utf-8")

    # Fehlermeldungen im Stream an die RetroHub-Startseite melden: mit dem Controller kann man sie
    # nicht wegdrücken (der steuert das Spiel), deshalb schließt RetroHub das Fenster nach kurzer Zeit
    dialog = root / "app" / "src" / "main" / "java" / "com" / "limelight" / "utils" / "Dialog.java"
    d = dialog.read_text(encoding="utf-8")
    anchor = ("    public static void displayDialog(final Activity activity, String title, String message, "
              "final boolean endAfterDismiss)\n    {\n")
    if anchor not in d:
        raise SystemExit("Dialog.displayDialog nicht gefunden")
    d = d.replace(anchor, anchor + f"""        {MARK}: Fehlermeldung im Stream melden
        if (endAfterDismiss && activity instanceof com.limelight.Game) {{
            activity.sendBroadcast(new android.content.Intent("de.retrohub.tv.STREAM_ERROR")
                    .setPackage(activity.getPackageName()).putExtra("message", message));
        }}
""", 1)
    dialog.write_text(d, encoding="utf-8")

    rules = root / "app" / "proguard-rules.pro"
    r = rules.read_text(encoding="utf-8")
    if "de.retrohub" not in r:
        r += "\n# RetroHub\n-keep class de.retrohub.tv.LetterRail { *; }\n"
        rules.write_text(r, encoding="utf-8")
    print(f"Moonlight {ml_version} angepasst: RetroHub {rh_version} (versionCode {version_code(rh_version)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
