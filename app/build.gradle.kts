import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.compose)
}

android {
    namespace = "org.lifeline.app"
    compileSdk {
        version = release(37)
    }

    defaultConfig {
        applicationId = "org.lifeline.app"
        minSdk = 29
        targetSdk = 37
        versionCode = 1
        versionName = "1.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"

        // Shown on screen ("build 28 Nov 18:40") so you can see both phones run the same APK.
        val buildTime = SimpleDateFormat("dd MMM HH:mm", Locale.US).format(Date())
        buildConfigField("String", "BUILD_TIME", "\"$buildTime\"")

        // Public key the app checks warnings with (WarningAuth.kt). The laptop creates it on its
        // first start (backend/keys, not in git). Without it the app rejects every warning.
        val keyFile = rootProject.file("backend/keys/warning_public.key")
        val warningKey = if (keyFile.exists()) keyFile.readText().trim() else ""
        if (warningKey.isEmpty()) {
            logger.warn("LifeLine: backend/keys/warning_public.key not found - this build will REJECT all " +
                "warnings. Run start.ps1 (or python backend/signing.py) once, then build again.")
        }
        buildConfigField("String", "WARNING_PUBLIC_KEY", "\"$warningKey\"")
    }

    buildTypes {
        release {
            optimization {
                enable = true
                packageScope = setOf("androidx.**", "kotlin.**", "kotlinx.**")
            }
        }
    }
    compileOptions {
        isCoreLibraryDesugaringEnabled = true
        sourceCompatibility = JavaVersion.VERSION_11
        targetCompatibility = JavaVersion.VERSION_11
    }
    buildFeatures {
        compose = true
        buildConfig = true
    }
}

dependencies {
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.activity.compose)
    implementation(libs.androidx.compose.material3)
    implementation(libs.androidx.compose.ui)
    implementation(libs.androidx.compose.ui.graphics)
    implementation(libs.androidx.compose.ui.tooling.preview)
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation("com.google.android.gms:play-services-nearby:19.3.0")
    // Ed25519 warning signatures (Android has it built in only from Android 13; we support 10+).
    implementation("org.bouncycastle:bcprov-jdk18on:1.87")
    coreLibraryDesugaring("com.android.tools:desugar_jdk_libs:2.1.5")
    testImplementation(libs.junit)
    androidTestImplementation(platform(libs.androidx.compose.bom))
    androidTestImplementation(libs.androidx.compose.ui.test.junit4)
    androidTestImplementation(libs.androidx.espresso.core)
    androidTestImplementation(libs.androidx.junit)
    debugImplementation(libs.androidx.compose.ui.test.manifest)
    debugImplementation(libs.androidx.compose.ui.tooling)
}