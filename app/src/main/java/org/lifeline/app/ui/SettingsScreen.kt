package org.lifeline.app.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import org.lifeline.app.BuildConfig
import org.lifeline.app.GatewayClient
import org.lifeline.app.Prefs
import org.lifeline.app.R
import org.lifeline.app.WarningAuth

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SettingsScreen(
    prefs: Prefs,
    dark: Boolean,
    onDarkChange: (Boolean) -> Unit,
    gatewayOn: Boolean,
    onGatewayChange: (Boolean) -> Unit,
    onBack: () -> Unit,
) {
    var token by remember { mutableStateOf(prefs.gatewayToken) }
    var address by remember { mutableStateOf(prefs.laptopAddress) }
    var never by remember { mutableStateOf(prefs.neverConnectTo) }
    val warningKey = WarningAuth.fingerprint(BuildConfig.WARNING_PUBLIC_KEY)

    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            TopAppBar(
                title = { Text("Settings", fontWeight = FontWeight.Bold) },
                navigationIcon = { IconButton(onClick = onBack) { Icon(painterResource(R.drawable.ic_back), contentDescription = "Back") } },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
            )
        },
    ) { inner ->
        Column(
            Modifier
                .fillMaxSize()
                .padding(inner)
                .consumeWindowInsets(inner)
                .imePadding()
                .verticalScroll(rememberScrollState())
                .padding(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Section("Appearance") {
                SwitchRow(
                    title = "Dark theme",
                    detail = "Easier on the eyes at night. Light is easier to read in sunlight.",
                    checked = dark,
                    onChange = onDarkChange,
                )
            }

            Section("Gateway") {
                SwitchRow(
                    title = "Gateway mode",
                    detail = "Turn on for the one phone connected to the laptop (USB cable or the laptop's hotspot). " +
                        "It passes everyone's reports to the rescue team.",
                    checked = gatewayOn,
                    onChange = onGatewayChange,
                )
                if (gatewayOn) {
                    OutlinedTextField(
                        value = token,
                        onValueChange = { token = it; prefs.gatewayToken = it },
                        label = { Text("Gateway token") },
                        supportingText = { Text("Shown by the laptop when the backend starts (backend\\.env)") },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                    OutlinedTextField(
                        value = address,
                        onValueChange = { address = it; prefs.laptopAddress = it },
                        label = { Text("Laptop address") },
                        supportingText = {
                            Text("USB cable: ${GatewayClient.USB_ADDRESS}\nWi-Fi: the address the laptop shows, e.g. 192.168.137.1")
                        },
                        singleLine = true,
                        modifier = Modifier.fillMaxWidth(),
                    )
                }
            }

            Section("This phone") {
                InfoRow("Phone id", prefs.deviceId)
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                InfoRow("Build", BuildConfig.BUILD_TIME)
                HorizontalDivider(color = MaterialTheme.colorScheme.outlineVariant)
                InfoRow(
                    "Warning key",
                    warningKey ?: "MISSING: warnings are rejected",
                    valueColor = if (warningKey == null) MaterialTheme.colorScheme.error else null,
                )
            }

            Section("Developer") {
                OutlinedTextField(
                    value = never,
                    onValueChange = { never = it; prefs.neverConnectTo = it },
                    label = { Text("Never connect to phone id") },
                    supportingText = { Text("For testing multi-hop. Restart the app after changing it.") },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
            Spacer(Modifier.height(16.dp))
        }
    }
}

@Composable
private fun Section(title: String, content: @Composable ColumnScope.() -> Unit) {
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        Text(
            title.uppercase(),
            style = MaterialTheme.typography.labelMedium,
            fontWeight = FontWeight.Bold,
            color = MaterialTheme.colorScheme.primary,
            modifier = Modifier.padding(start = 4.dp),
        )
        Card(
            colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
            elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
        ) {
            Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp), content = content)
        }
    }
}

@Composable
private fun SwitchRow(title: String, detail: String, checked: Boolean, onChange: (Boolean) -> Unit) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
            Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
        Spacer(Modifier.width(12.dp))
        Switch(checked = checked, onCheckedChange = onChange)
    }
}

@Composable
private fun InfoRow(label: String, value: String, valueColor: Color? = null) {
    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(label, style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
        Text(
            value,
            style = MaterialTheme.typography.bodyMedium,
            fontWeight = FontWeight.Medium,
            color = valueColor ?: MaterialTheme.colorScheme.onSurfaceVariant,
        )
    }
}
