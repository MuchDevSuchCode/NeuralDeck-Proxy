package com.neuraldeck.chat

import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.viewModels
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.core.content.ContextCompat
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.lifecycleScope
import com.neuraldeck.chat.assist.AssistSession
import com.neuraldeck.chat.ui.ChatViewModel
import com.neuraldeck.chat.ui.DeckLinks
import com.neuraldeck.chat.ui.LiveScreen
import com.neuraldeck.chat.ui.LocalDeckLinks
import com.neuraldeck.chat.ui.OverlayPanel
import com.neuraldeck.chat.ui.theme.LumenTheme
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch

/**
 * Lumen over whatever is on screen, as the Gemini overlay: a sheet at the
 * bottom with a fresh chat, opened by the assistant gesture, the
 * quick-settings tile, the widget or the lock screen. Live and the full
 * app are one tap away. On the lock screen it starts a chat with tools
 * off, and the full app asks for the unlock first.
 */
class OverlayActivity : ComponentActivity() {
    private val vm: ChatViewModel by viewModels()
    private var locked by mutableStateOf(false)

    private var permissionReply: CompletableDeferred<Boolean>? = null
    private val permissionLauncher = registerForActivityResult(ActivityResultContracts.RequestMultiplePermissions()) { result ->
        permissionReply?.complete(result.values.all { it })
        permissionReply = null
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        enableEdgeToEdge()
        super.onCreate(savedInstanceState)
        setShowWhenLocked(true)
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
        if (savedInstanceState == null) start(intent)
        setContent {
            val settings by vm.settings.collectAsStateWithLifecycle()
            val live by vm.live.collectAsStateWithLifecycle()
            val links = remember(settings.deckBase, settings.deckSession) {
                DeckLinks(settings.deckBase, settings.deckSession, vm.deck.client, vm::openGenerated)
            }
            LumenTheme(mode = settings.theme) {
                CompositionLocalProvider(LocalDeckLinks provides links) {
                    if (live != null) LiveScreen(vm)
                    else OverlayPanel(vm, locked = locked, typeFirst = intent.getStringExtra(EXTRA_MODE) == MODE_TYPE,
                        autoScreen = intent.getStringExtra(EXTRA_MODE) == MODE_ASSIST && settings.assistScreen,
                        onClose = ::close, onOpenApp = ::openApp)
                }
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        start(intent)
    }

    private fun start(intent: Intent) {
        val km = getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
        locked = km.isKeyguardLocked
        vm.endLive()
        vm.stopVoice()
        vm.newChat()
        if (locked) vm.lockScreenMode()
        lifecycleScope.launch {
            val s = (application as NeuralDeckApp).settings.flow.first()
            if (locked && !s.lockScreenAssist) {
                km.requestDismissKeyguard(this@OverlayActivity, object : KeyguardManager.KeyguardDismissCallback() {
                    override fun onDismissSucceeded() { locked = false }
                    override fun onDismissCancelled() { close() }
                })
            }
            when (intent.getStringExtra(EXTRA_MODE)) {
                MODE_VOICE, MODE_ASSIST -> vm.startVoice()
                MODE_LIVE -> vm.startLive()
            }
        }
    }

    private fun close() {
        vm.endLive()
        vm.stopVoice()
        AssistSession.current?.get()?.hide()
        finish()
    }

    /** The full app, on the chat this sheet started; past the lock screen first if need be. */
    private fun openApp() {
        val go = {
            startActivity(Intent(this, MainActivity::class.java)
                .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP)
                .putExtra(MainActivity.EXTRA_OPEN_CHAT, vm.currentId.value))
            close()
        }
        val km = getSystemService(Context.KEYGUARD_SERVICE) as KeyguardManager
        if (km.isKeyguardLocked) km.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
            override fun onDismissSucceeded() { go() }
        }) else go()
    }

    override fun onDestroy() {
        if (isFinishing) AssistSession.current?.get()?.hide()
        super.onDestroy()
    }

    companion object {
        const val EXTRA_MODE = "mode"
        /** The assistant gesture: listening, with the screen on offer. */
        const val MODE_ASSIST = "assist"
        const val MODE_VOICE = "voice"
        const val MODE_LIVE = "live"
        /** The widget's text pill: the keyboard. */
        const val MODE_TYPE = "type"
    }
}
