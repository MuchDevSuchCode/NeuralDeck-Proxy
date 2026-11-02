package com.neuraldeck.chat

import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CompletableDeferred
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.viewModels
import androidx.compose.runtime.getValue
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import com.neuraldeck.chat.ui.AppRoot
import com.neuraldeck.chat.ui.ChatViewModel
import com.neuraldeck.chat.ui.theme.LumenTheme

class MainActivity : ComponentActivity() {
    private val vm: ChatViewModel by viewModels()

    /** Tools that need a runtime permission (location, calendar, contacts, notifications) ask through here. */
    private var permissionReply: CompletableDeferred<Boolean>? = null
    private val permissionLauncher = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result ->
        permissionReply?.complete(result.values.all { it })
        permissionReply = null
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        vm.permissionRequester = { perms ->
            val missing = perms.filter { ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED }
            if (missing.isEmpty()) true else {
                val d = CompletableDeferred<Boolean>()
                permissionReply?.cancel()
                permissionReply = d
                permissionLauncher.launch(missing.toTypedArray())
                d.await()
            }
        }
        handleShare(intent)
        handleVoice(intent)
        handleOpen(intent)
        setContent {
            val settings by vm.settings.collectAsStateWithLifecycle()
            LumenTheme(mode = settings.theme) {
                AppRoot(vm)
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        handleShare(intent)
        handleVoice(intent)
        handleOpen(intent)
    }

    /** "Open Lumen" from the overlay: the chat it started. */
    private fun handleOpen(intent: Intent?) {
        val id = intent?.getStringExtra(EXTRA_OPEN_CHAT) ?: return
        vm.openConversation(id)
        intent.removeExtra(EXTRA_OPEN_CHAT)
    }

    companion object { const val EXTRA_OPEN_CHAT = "openChat" }

    override fun onResume() {
        super.onResume()
        // chats changed in the browser or by the deck's scheduler since the app was last in front
        vm.syncChats(quiet = true, throttleMs = 30_000)
    }

    /**
     * The assistant gesture (ACTION_ASSIST), a headset's voice key
     * (VOICE_COMMAND) and Google Assistant's "search for … on Lumen" (a VIEW
     * with the words in "query") all start a spoken turn.
     */
    private fun handleVoice(intent: Intent?) {
        when (intent?.action) {
            Intent.ACTION_ASSIST, Intent.ACTION_VOICE_COMMAND -> vm.startVoice()
            Intent.ACTION_VIEW -> intent.getStringExtra("query")?.takeIf { it.isNotBlank() }?.let { vm.voiceAsk(it) } ?: return
            else -> return
        }
        intent.action = null
    }

    private fun handleShare(intent: Intent?) {
        if (intent?.action != Intent.ACTION_SEND) return
        // shared things start a fresh chat, and a reply still streaming is stopped rather than left to a chat that is no longer open
        vm.stop()
        vm.newChat()
        intent.getStringExtra(Intent.EXTRA_TEXT)?.let { vm.sharedText.value = it }
        val uri: Uri? = if (Build.VERSION.SDK_INT >= 33) intent.getParcelableExtra(Intent.EXTRA_STREAM, Uri::class.java)
        else @Suppress("DEPRECATION") intent.getParcelableExtra(Intent.EXTRA_STREAM)
        if (uri != null) {
            if (intent.type?.startsWith("image/") == true) vm.addImage(uri) else vm.addFile(uri)
        }
        intent.action = null
    }
}
