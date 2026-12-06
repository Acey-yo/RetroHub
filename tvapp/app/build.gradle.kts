plugins {
    id("com.android.application")
    id("org.jetbrains.kotlin.android")
}

android {
    namespace = "de.retrohub.tv"
    compileSdk = 35

    defaultConfig {
        applicationId = "de.retrohub.tv"
        minSdk = 22          // Fire OS 5 und neuer
        targetSdk = 34
        versionCode = 1
        versionName = "0.1.0"
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Für eigene Geräte reicht die Debug-Signatur; für eine echte Release-Signatur
            // signingConfigs anlegen (siehe README).
            signingConfig = signingConfigs.getByName("debug")
        }
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    kotlinOptions {
        jvmTarget = "17"
    }
}
