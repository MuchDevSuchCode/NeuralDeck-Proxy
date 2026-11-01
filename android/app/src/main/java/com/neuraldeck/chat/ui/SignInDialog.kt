package com.neuraldeck.chat.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.outlined.Key
import androidx.compose.material.icons.outlined.Person
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.launch

private enum class SignInWay { USER, TOKEN }

/**
 * "Sign in…" from the account circle or the empty chat: first a choice of
 * two ways, then the form for the one picked.
 *
 *  - Username: a deck account. Signs in to the dashboard and keeps the
 *    session, which unlocks its tools (web search, pictures, documents)
 *    and the chats shared with the web Chat tab.
 *  - Token: a proxy auth token. Saved as the app's API key and tried on
 *    the proxy's model list right away, so a bad paste shows here and not
 *    as a failed chat later.
 */
@Composable
fun SignInDialog(vm: ChatViewModel, onClose: () -> Unit) {
    val settings by vm.settings.collectAsStateWithLifecycle()
    val deckState by vm.deckState.collectAsStateWithLifecycle()
    val scope = rememberCoroutineScope()
    var way by rememberSaveable { mutableStateOf<SignInWay?>(null) }

    // deck account
    var user by rememberSaveable { mutableStateOf(settings.deckUser) }
    var password by remember { mutableStateOf("") }
    var attempted by remember { mutableStateOf(false) }
    LaunchedEffect(deckState) { if (attempted && deckState is DeckState.SignedIn) onClose() }

    // proxy token
    var token by remember { mutableStateOf(settings.apiKey) }
    var testing by remember { mutableStateOf(false) }
    var verdict by remember { mutableStateOf<Pair<Boolean, String>?>(null) }

    AlertDialog(
        onDismissRequest = onClose,
        title = { Text(when (way) { null -> "Sign in"; SignInWay.USER -> "Deck account"; SignInWay.TOKEN -> "Proxy token" }) },
        text = {
            when (way) {
                null -> Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                    WayRow(Icons.Outlined.Person, "Username",
                        "A deck account. Unlocks web search, pictures, documents and the chats you share with the web Chat tab.") { way = SignInWay.USER }
                    WayRow(Icons.Outlined.Key, "Token",
                        "A proxy auth token. Saved as the app's API key and tested against the proxy, for chatting with the models.") { way = SignInWay.TOKEN }
                }
                SignInWay.USER -> Column {
                    OutlinedTextField(
                        value = user, onValueChange = { user = it }, label = { Text("User name") }, singleLine = true,
                        shape = MaterialTheme.shapes.medium, modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
                    )
                    OutlinedTextField(
                        value = password, onValueChange = { password = it }, label = { Text("Password") }, singleLine = true,
                        visualTransformation = PasswordVisualTransformation(),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                        shape = MaterialTheme.shapes.medium, modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
                    )
                    val st = deckState
                    when {
                        attempted && st is DeckState.Connecting -> Status("Signing in…", busy = true)
                        attempted && st is DeckState.SignedOut -> Status(st.message ?: "The deck did not accept that sign-in.", error = true)
                        else -> Text("The deck at ${settings.deckBase}", style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant, modifier = Modifier.padding(top = 4.dp))
                    }
                }
                SignInWay.TOKEN -> Column {
                    OutlinedTextField(
                        value = token, onValueChange = { token = it; verdict = null }, label = { Text("Token") },
                        placeholder = { Text("nd_…") }, singleLine = true,
                        textStyle = MaterialTheme.typography.bodyMedium.copy(fontFamily = FontFamily.Monospace),
                        keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password, autoCorrectEnabled = false),
                        shape = MaterialTheme.shapes.medium, modifier = Modifier.fillMaxWidth().padding(vertical = 6.dp),
                    )
                    val v = verdict
                    when {
                        testing -> Status("Saved. Testing it on the proxy…", busy = true)
                        v != null -> Status(v.second, error = !v.first)
                        else -> Text("Made under Settings → Proxy Auth Tokens on the deck. Tested on ${settings.baseUrl}.",
                            style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                            modifier = Modifier.padding(top = 4.dp))
                    }
                }
            }
        },
        confirmButton = {
            when (way) {
                null -> {}
                SignInWay.USER -> Button(
                    onClick = { attempted = true; vm.deckLogin(user, password) },
                    enabled = user.isNotBlank() && password.isNotEmpty() && deckState !is DeckState.Connecting,
                ) { Text("Sign in") }
                SignInWay.TOKEN -> if (verdict?.first == true) Button(onClick = onClose) { Text("Done") }
                else Button(
                    onClick = { scope.launch { testing = true; verdict = vm.saveAndTestToken(token); testing = false } },
                    enabled = token.isNotBlank() && !testing,
                ) { Text("Save & test") }
            }
        },
        dismissButton = {
            TextButton(onClick = { if (way == null) onClose() else { way = null; attempted = false; verdict = null } }) {
                Text(if (way == null) "Cancel" else "Back")
            }
        },
    )
}

@Composable
private fun WayRow(icon: ImageVector, title: String, help: String, onClick: () -> Unit) {
    Row(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.large).background(MaterialTheme.colorScheme.surfaceContainerHighest)
            .clickable(onClick = onClick).padding(horizontal = 14.dp, vertical = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(icon, null, Modifier.size(24.dp), tint = MaterialTheme.colorScheme.primary)
        Spacer(Modifier.width(14.dp))
        Column {
            Text(title, style = MaterialTheme.typography.titleMedium)
            Text(help, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
        }
    }
}

@Composable
private fun Status(text: String, busy: Boolean = false, error: Boolean = false) {
    Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(top = 6.dp)) {
        if (busy) { CircularProgressIndicator(Modifier.size(16.dp), strokeWidth = 2.dp); Spacer(Modifier.width(10.dp)) }
        Text(text, style = MaterialTheme.typography.bodyMedium,
            color = if (error) MaterialTheme.colorScheme.error else MaterialTheme.colorScheme.onSurfaceVariant)
    }
}
