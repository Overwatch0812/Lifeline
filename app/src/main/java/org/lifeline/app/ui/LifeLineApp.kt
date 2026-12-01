package org.lifeline.app.ui

import androidx.activity.compose.BackHandler
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import org.lifeline.app.Prefs
import org.lifeline.app.ui.theme.LifeLineTheme

/** The whole app: Home, and Settings behind the ⚙ button. Theme and gateway switch live here so both screens share them. */
@Composable
fun LifeLineApp(prefs: Prefs, onConnect: () -> Unit) {
    var dark by remember { mutableStateOf(prefs.darkTheme) }
    var gatewayOn by remember { mutableStateOf(prefs.gatewayMode) }
    var showSettings by rememberSaveable { mutableStateOf(false) }

    LifeLineTheme(darkTheme = dark) {
        if (showSettings) {
            BackHandler { showSettings = false }
            SettingsScreen(
                prefs = prefs,
                dark = dark,
                onDarkChange = { dark = it; prefs.darkTheme = it },
                gatewayOn = gatewayOn,
                onGatewayChange = { gatewayOn = it; prefs.gatewayMode = it },
                onBack = { showSettings = false },
            )
        } else {
            HomeScreen(
                prefs = prefs,
                gatewayOn = gatewayOn,
                onConnect = onConnect,
                onOpenSettings = { showSettings = true },
            )
        }
    }
}
