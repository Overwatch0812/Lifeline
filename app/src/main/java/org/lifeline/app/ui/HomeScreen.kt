package org.lifeline.app.ui

import android.widget.Toast
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.consumeWindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Scaffold
import androidx.compose.material3.SuggestionChip
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TopAppBar
import androidx.compose.material3.TopAppBarDefaults
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import org.lifeline.app.Fix
import org.lifeline.app.LocationTracker
import org.lifeline.app.MeshService
import org.lifeline.app.Prefs
import org.lifeline.app.Protocol
import org.lifeline.app.R
import org.lifeline.app.UiMessage
import org.lifeline.app.ui.theme.LifeLineColors

/** One-tap words for people who cannot type much. Tapping adds the word to the message. */
private val QUICK_REPORTS = listOf(
    "Injured", "Trapped", "Need water", "Need food", "Need medicine", "Fire", "Flooding", "I am safe"
)

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun HomeScreen(prefs: Prefs, gatewayOn: Boolean, onConnect: () -> Unit, onOpenSettings: () -> Unit) {
    val peers by MeshService.peers.collectAsState()
    val status by MeshService.status.collectAsState()
    val gateway by MeshService.gatewayStatus.collectAsState()
    val messages by MeshService.messages.collectAsState()
    val acked by MeshService.acked.collectAsState()
    val waiting by MeshService.pendingCount.collectAsState()
    val fix by LocationTracker.fix.collectAsState()
    val locState by LocationTracker.state.collectAsState()
    var confirmDiscard by remember { mutableStateOf(false) }

    Scaffold(
        containerColor = MaterialTheme.colorScheme.background,
        topBar = {
            TopAppBar(
                title = {
                    Column {
                        Text("LifeLine", fontWeight = FontWeight.Bold)
                        Text(
                            "Phone ${prefs.deviceId}" + if (gatewayOn) " · Gateway" else "",
                            style = MaterialTheme.typography.labelMedium,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                },
                actions = {
                    IconButton(onClick = onOpenSettings) {
                        Icon(painterResource(R.drawable.ic_settings), contentDescription = "Settings")
                    }
                },
                colors = TopAppBarDefaults.topAppBarColors(containerColor = MaterialTheme.colorScheme.background),
            )
        },
    ) { inner ->
        LazyColumn(
            modifier = Modifier.fillMaxSize().padding(inner).consumeWindowInsets(inner).imePadding(),
            contentPadding = PaddingValues(horizontal = 16.dp, vertical = 8.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            item {
                StatusCard(
                    peers = peers, status = status, locState = locState, fix = fix,
                    gatewayOn = gatewayOn, gateway = gateway, waiting = waiting,
                    laptopAddress = prefs.laptopAddress,
                    onConnect = onConnect, onDiscard = { confirmDiscard = true },
                )
            }
            item { ReportCard(hasPosition = fix != null) }
            item {
                Text(
                    "Messages",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.SemiBold,
                    modifier = Modifier.padding(top = 8.dp, start = 4.dp),
                )
            }
            if (messages.isEmpty()) {
                item {
                    Text(
                        "No messages yet. Reports from nearby phones and warnings from the rescue team appear here.",
                        style = MaterialTheme.typography.bodyMedium,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(horizontal = 4.dp),
                    )
                }
            }
            items(messages) { m -> MessageItem(m, acked) }
            item { Spacer(Modifier.height(16.dp)) }
        }
    }

    if (confirmDiscard) {
        AlertDialog(
            onDismissRequest = { confirmDiscard = false },
            title = { Text("Discard $waiting waiting message${if (waiting == 1) "" else "s"}?") },
            text = {
                Text("They have not reached the laptop yet. Once discarded they are gone for good. " +
                    "Keep them if they could be real reports: they are sent as soon as the laptop accepts this phone.")
            },
            confirmButton = {
                TextButton(onClick = { MeshService.instance?.discardPending(); confirmDiscard = false }) { Text("Discard") }
            },
            dismissButton = { TextButton(onClick = { confirmDiscard = false }) { Text("Keep") } },
        )
    }
}

// ------------------------------------------------------------------ status

@Composable
private fun StatusCard(
    peers: List<String>,
    status: String,
    locState: LocationTracker.State,
    fix: Fix?,
    gatewayOn: Boolean,
    gateway: String,
    waiting: Int,
    laptopAddress: String,
    onConnect: () -> Unit,
    onDiscard: () -> Unit,
) {
    val c = LifeLineColors.status
    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(14.dp)) {
            // Mesh
            if (peers.isEmpty()) {
                // Full mesh status, incl. the "found N | connected N" line (and ADV/DISC errors, if any).
                // "Searching for phones…" only repeats the title, so leave it out.
                StatusRow(
                    c.warn,
                    "Looking for nearby phones",
                    status.lines().filterNot { it.startsWith("Searching for phones") }.joinToString("\n"),
                )
                Button(onClick = onConnect, modifier = Modifier.fillMaxWidth().height(48.dp)) { Text("Connect to mesh") }
            } else {
                StatusRow(
                    c.good,
                    "Connected to ${peers.size} phone${if (peers.size == 1) "" else "s"}",
                    listOf(peers.joinToString(" · "), status).filter { it.isNotBlank() }.joinToString("\n"),
                )
            }

            // Location
            when (locState) {
                LocationTracker.State.NO_PERMISSION ->
                    StatusRow(c.bad, "Location permission needed", "Reports go out without your position")
                LocationTracker.State.LOCATION_OFF ->
                    StatusRow(c.bad, "Location is off", "Turn it on so rescuers can find you")
                else -> if (fix == null) {
                    StatusRow(c.warn, "Finding your position…", "Outdoors, GPS can take up to a minute")
                } else {
                    val age = fix.ageS()
                    StatusRow(
                        if (age < 120) c.good else c.warn,
                        "Position ±${fix.accuracyM} m",
                        String.format(java.util.Locale.US, "%.5f, %.5f · %s", fix.lat, fix.lon,
                            if (age < 60) "now" else "${age / 60} min ago"),
                    )
                }
            }

            // Gateway (only on the phone that talks to the laptop)
            if (gatewayOn) {
                val waitingText = if (waiting > 0) "$waiting message${if (waiting == 1) "" else "s"} waiting to be sent" else null
                when {
                    gateway.contains("laptop OK") ->
                        StatusRow(c.good, "Laptop connected", waitingText ?: "Reports go straight to the rescue team")
                    gateway.contains("wrong token") ->
                        StatusRow(c.bad, "Wrong gateway token", listOfNotNull("Check it in Settings", waitingText).joinToString(" · "))
                    gateway.contains("NOT reachable") ->
                        StatusRow(c.bad, "Laptop not reachable",
                            listOfNotNull("USB cable or the laptop's hotspot · $laptopAddress", waitingText).joinToString("\n"))
                    else -> StatusRow(c.warn, "Checking the laptop…", waitingText)
                }
                if (waiting > 0) {
                    OutlinedButton(onClick = onDiscard, modifier = Modifier.fillMaxWidth()) { Text("Discard waiting messages") }
                }
            }
        }
    }
}

@Composable
private fun StatusRow(color: Color, title: String, detail: String?) {
    Row(verticalAlignment = Alignment.Top) {
        Box(
            Modifier
                .padding(top = 6.dp)
                .size(12.dp)
                .clip(CircleShape)
                .background(color)
        )
        Spacer(Modifier.width(12.dp))
        Column {
            Text(title, style = MaterialTheme.typography.titleSmall, fontWeight = FontWeight.SemiBold)
            if (!detail.isNullOrBlank()) {
                Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
            }
        }
    }
}

// ------------------------------------------------------------------ send a report

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun ReportCard(hasPosition: Boolean) {
    val context = LocalContext.current
    var text by rememberSaveable { mutableStateOf("") }

    Card(
        colors = CardDefaults.cardColors(containerColor = MaterialTheme.colorScheme.surfaceContainerLow),
        elevation = CardDefaults.cardElevation(defaultElevation = 1.dp),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            Text("Send a report", style = MaterialTheme.typography.titleMedium, fontWeight = FontWeight.SemiBold)
            Text(
                "Goes to nearby phones and on to the rescue team. " +
                    if (hasPosition) "Your position is added automatically." else "Your position is added once it is found.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            FlowRow(
                horizontalArrangement = Arrangement.spacedBy(8.dp),
                verticalArrangement = Arrangement.spacedBy(0.dp),
            ) {
                QUICK_REPORTS.forEach { q ->
                    SuggestionChip(onClick = { text = addQuick(text, q) }, label = { Text(q) })
                }
            }
            OutlinedTextField(
                value = text,
                onValueChange = { text = it.take(Protocol.MAX_TEXT) },
                placeholder = { Text("What is happening? Any language") },
                minLines = 3,
                supportingText = { Text("${text.length} / ${Protocol.MAX_TEXT}") },
                modifier = Modifier.fillMaxWidth(),
            )
            Button(
                onClick = {
                    val svc = MeshService.instance
                    if (svc == null) {
                        Toast.makeText(context, "The mesh is still starting, try again in a moment", Toast.LENGTH_SHORT).show()
                    } else {
                        svc.sendReport(text.trim()); text = ""
                        Toast.makeText(context, "Report sent", Toast.LENGTH_SHORT).show()
                    }
                },
                enabled = text.isNotBlank(),
                shape = RoundedCornerShape(14.dp),
                modifier = Modifier.fillMaxWidth().height(54.dp),
            ) { Text("Send report", style = MaterialTheme.typography.titleMedium) }
        }
    }
}

private fun addQuick(text: String, word: String): String = when {
    text.isBlank() -> word
    text.contains(word, ignoreCase = true) -> text
    else -> "${text.trimEnd().trimEnd(',')}, $word"
}.take(Protocol.MAX_TEXT)

// ------------------------------------------------------------------ messages

private val WARNING_LINE = Regex("""^⚠ WARNING \[(.*?)] (.*?): (.*?)\s+\((.*)\)$""")
private val PHONE_LINE = Regex("""^([0-9A-F]{4})(?: \(via ([0-9A-F]{4})\))?: (.*)$""", RegexOption.DOT_MATCHES_ALL)

@Composable
private fun MessageItem(m: UiMessage, acked: Set<String>) {
    val warningId = m.warningId
    when {
        warningId != null -> WarningCard(m.text, warningId, warningId in acked)
        m.text.startsWith("me: ") -> Bubble(m.text.removePrefix("me: "), label = "You", mine = true)
        m.text.startsWith("✗ ") -> Text(
            m.text,
            style = MaterialTheme.typography.bodySmall,
            fontStyle = FontStyle.Italic,
            color = MaterialTheme.colorScheme.outline,
            modifier = Modifier.padding(horizontal = 4.dp),
        )
        else -> {
            val p = PHONE_LINE.matchEntire(m.text)
            if (p != null) {
                val (from, via, body) = p.destructured
                Bubble(body, label = "Phone $from" + if (via.isNotEmpty()) " · via $via" else "", mine = false)
            } else {
                Bubble(m.text, label = null, mine = false)
            }
        }
    }
}

@Composable
private fun Bubble(text: String, label: String?, mine: Boolean) {
    Row(Modifier.fillMaxWidth(), horizontalArrangement = if (mine) Arrangement.End else Arrangement.Start) {
        Surface(
            color = if (mine) MaterialTheme.colorScheme.primaryContainer else MaterialTheme.colorScheme.surfaceContainerHigh,
            contentColor = if (mine) MaterialTheme.colorScheme.onPrimaryContainer else MaterialTheme.colorScheme.onSurface,
            shape = RoundedCornerShape(
                topStart = 18.dp, topEnd = 18.dp,
                bottomStart = if (mine) 18.dp else 4.dp, bottomEnd = if (mine) 4.dp else 18.dp,
            ),
            modifier = Modifier.fillMaxWidth(0.85f),
        ) {
            Column(Modifier.padding(horizontal = 14.dp, vertical = 10.dp)) {
                if (label != null) {
                    Text(label, style = MaterialTheme.typography.labelMedium, fontWeight = FontWeight.SemiBold)
                    Spacer(Modifier.height(2.dp))
                }
                Text(text, style = MaterialTheme.typography.bodyLarge)
            }
        }
    }
}

@Composable
private fun WarningCard(line: String, warningId: String, confirmed: Boolean) {
    val w = WARNING_LINE.matchEntire(line)
    val severity = w?.groupValues?.get(1).orEmpty()
    val hazard = w?.groupValues?.get(2) ?: "Warning"
    val action = w?.groupValues?.get(3) ?: line
    val source = w?.groupValues?.get(4)

    Card(
        colors = CardDefaults.cardColors(
            containerColor = MaterialTheme.colorScheme.errorContainer,
            contentColor = MaterialTheme.colorScheme.onErrorContainer,
        ),
        modifier = Modifier.fillMaxWidth(),
    ) {
        Column(Modifier.padding(16.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
            Text(
                "⚠  WARNING" + if (severity.isNotBlank()) " · ${severity.uppercase()}" else "",
                style = MaterialTheme.typography.labelLarge,
                fontWeight = FontWeight.Bold,
                color = MaterialTheme.colorScheme.error,
            )
            Text(hazard, style = MaterialTheme.typography.headlineSmall, fontWeight = FontWeight.Bold)
            Text(action, style = MaterialTheme.typography.bodyLarge)
            if (!source.isNullOrBlank()) {
                Text(source.replaceFirstChar { it.uppercase() }, style = MaterialTheme.typography.bodySmall)
            }
            HorizontalDivider(Modifier.padding(vertical = 4.dp), color = MaterialTheme.colorScheme.error.copy(alpha = 0.25f))
            if (confirmed) {
                Text(
                    "✓ Got it: the rescue team will see you received this",
                    style = MaterialTheme.typography.labelLarge,
                    fontWeight = FontWeight.SemiBold,
                    color = LifeLineColors.status.good,
                )
            } else {
                Button(
                    onClick = { MeshService.instance?.sendAck(warningId) },
                    colors = ButtonDefaults.buttonColors(
                        containerColor = MaterialTheme.colorScheme.error,
                        contentColor = MaterialTheme.colorScheme.onError,
                    ),
                    shape = RoundedCornerShape(14.dp),
                    modifier = Modifier.fillMaxWidth().height(52.dp),
                ) { Text("Got it", style = MaterialTheme.typography.titleMedium) }
                Text(
                    "Lets the rescue team know you received this warning.",
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.fillMaxWidth(),
                    textAlign = TextAlign.Center,
                )
            }
        }
    }
}
