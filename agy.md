# Lumen Native Android App — Code & UI/UX Review

This document presents a comprehensive review of **Lumen** (`com.neuraldeck.chat`), the native Android client for NeuralDeck located in [`android/`](file:///C:/code/NeuralDeck-Proxy/android).

- **Part 1** covers **Core Code Findings** (bugs, resource/storage leaks, concurrency/state defects, networking/security issues, and architectural improvements).
- **Part 2** covers **UI/UX & Styling Findings** (interaction bugs, layout/scrolling defects, accessibility gaps, and visual/UX improvement opportunities).

---

## Part 1: Core Code Review

### 1.1 Bugs & Defects (High Priority)

#### 1. `onLongClick` on Drawer Conversation Rows Never Fires
- **Location:** [`Drawer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Drawer.kt#L193-L199)
- **Issue:** `NavigationDrawerItem` is given `onClick = { onOpen(c.id) }` **and** an outer `Modifier.weight(1f).combinedClickable(onClick = { onOpen(c.id) }, onLongClick = { menuFor = c })`. Because Material 3's `NavigationDrawerItem` wraps its content in an internal clickable `Surface`, the inner surface consumes all pointer events and the outer `combinedClickable`'s `onLongClick` is never triggered.
- **Impact:** Long-pressing a conversation in the drawer to open the context menu (documented in [`README.md`](file:///C:/code/NeuralDeck-Proxy/android/README.md#L13) and [`Drawer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Drawer.kt#L72-L73)) does not work; users can only open the menu via the trailing `⋮` button.
- **Recommendation:** Either build a custom row with `combinedClickable` (matching the drawer item styling) or pass pointer input handling before the inner clickable surface.

#### 2. User Message Long-Press Menu Conflicts with Text Selection
- **Location:** [`MessageItem.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/MessageItem.kt#L83-L101)
- **Issue:** `UserMessage` attaches `.combinedClickable(onClick = {}, onLongClick = { menu = true })` to the bubble `Box`, while its child is either `MarkdownText` (an `AndroidView` wrapping a `TextView` with `setTextIsSelectable(true)`) or `SelectionContainer { Text(...) }`. Both `TextView` selection and Compose's `SelectionContainer` consume long-press gestures on the text itself.
- **Impact:** Long-pressing on the text of a user message triggers text selection handles rather than opening the `Copy / Edit / Delete` dropdown menu, unless the user long-presses the narrow padding border of the bubble. Additionally, if a user message has only an image attachment and blank text (`message.content.isNotBlank()` is `false` at [`MessageItem.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/MessageItem.kt#L82)), the bubble and its `DropdownMenu` are not rendered at all, making an image-only user message impossible to delete or edit.
- **Recommendation:** Provide explicit action icons or a `⋮` menu trigger for user messages (including attachment-only messages), or disable inline text selection on user bubbles in favor of the long-press menu (with a "Select text" or "Copy" option).

#### 3. Orphaned Image Attachment Files on `regenerate`, `editAndResend`, `continueMessage`, and `newChat`
- **Location:** [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L594-L605) and [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L783-L814)
- **Issue:**
  1. `regenerate`, `editAndResend`, and `continueMessage` call `db.messages().deleteFrom(message.conversationId, ...)` without first deleting on-disk image files (`deleteAttachmentFiles(m)`) for the discarded messages.
  2. `newChat()` and `openConversation()` reset `_pending.value = emptyList()` without deleting any already-imported JPEG files in `_pending` (unlike `removeAttachment()` at [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L679-L684), which deletes the file).
- **Impact:** JPEG files in `filesDir/attachments/` are permanently leaked on internal storage whenever a user edits an earlier turn, regenerates prior to an image turn, or switches chats while attachments are staged in the composer.
- **Recommendation:** Query messages with `position >= fromPosition` and call `deleteAttachmentFiles` before `deleteFrom`, and clean up staged `_pending` files when clearing `_pending` without sending.

#### 4. EXIF Orientation Stripped When Importing Photos
- **Location:** [`Images.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/util/Images.kt#L30-L52)
- **Issue:** `Images.importImage` decodes the image stream using `BitmapFactory.decodeStream` and re-compresses it to JPEG without reading or applying EXIF orientation (`ExifInterface`).
- **Impact:** Photos taken in portrait orientation on most Android cameras (which store sensor pixels landscape with an EXIF rotation tag of 90° or 270°) are saved, displayed, and sent to vision/img2img models rotated sideways or upside-down.
- **Recommendation:** Read `ExifInterface` orientation from the input stream and apply a `Matrix` rotation/flip before compressing to JPEG.

#### 5. `Settings.deckBase` Corrupts IPv6 Addresses and Downgrades `https://` to `http://`
- **Location:** [`Settings.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/Settings.kt#L160-L170)
- **Issue:**
  ```kotlin
  val hostPort = baseUrl.removePrefix("http://").removePrefix("https://").substringBefore('/')
  if (!hostPort.contains(':')) return baseUrl
  return "http://${hostPort.substringBefore(':')}:8770"
  ```
  1. If `baseUrl` uses `https://host:8080`, `deckBase` strips `https://` and hardcodes `http://`.
  2. If `baseUrl` uses an IPv6 literal (e.g., `http://[fd00::1]:8080` or `http://[fd00::1]`), `hostPort.substringBefore(':')` splits inside the IPv6 address, producing an invalid URL (`http://[fd00:8770`).
- **Recommendation:** Parse `baseUrl` with `okhttp3.HttpUrl.Companion.toHttpUrlOrNull()` or `java.net.URI` and construct the default deck URL using the parsed scheme and host.

#### 6. Thread / Executor Leak on Location Requests
- **Location:** [`Location.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/util/Location.kt#L31) and [`DeviceTools.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/tools/DeviceTools.kt#L100)
- **Issue:** Both `currentLocation()` and `LocationTool.run()` pass `Executors.newSingleThreadExecutor()` to `LocationManager.getCurrentLocation(...)` without ever calling `shutdown()` on the executor. Additionally, `LocationTool.run()` duplicates the location-fetching logic in `Location.kt` instead of calling `currentLocation(c)`.
- **Impact:** Every fresh location lookup leaks an unclosed single-thread executor and its underlying OS thread.
- **Recommendation:** Use `ContextCompat.getMainExecutor(c)` or `Dispatchers.IO.asExecutor()`, and deduplicate `LocationTool` by calling `currentLocation(c)`.

#### 7. `Voice.play` Cancellation Race & Premature Temp File Deletion
- **Location:** [`Voice.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/voice/Voice.kt#L229-L266)
- **Issue:**
  1. In `speakFromServer`, `try { play(file) } finally { file.delete() }` deletes `file` as soon as `play(file)` is cancelled.
  2. Inside `play(file)`, `val mp = MediaPlayer()` is created immediately, and initialization is posted to the main thread (`main.post { ... }`), while cancellation posts `main.post { releasePlayer() }`. If the coroutine is cancelled before the first `main.post` runs, `file.delete()` executes on the coroutine thread *before* `mp.setDataSource(file.path)` runs on the main thread, and if `cont.invokeOnCancellation` ran before `player = mp`, `mp` is never released.
- **Recommendation:** Check `if (!cont.isActive) { mp.release(); return@post }` at the top of the `main.post` block in `play()`, and delete the temp file only after `releasePlayer()` has completed. Also clean up any stale `tts-*` files in `app.cacheDir` on startup.

#### 8. Uninterruptible Socket Reads in `McpManager.rpc`
- **Location:** [`Mcp.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/tools/Mcp.kt#L49) and [`Mcp.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/tools/Mcp.kt#L133-L166)
- **Issue:** `McpManager.client` configures `.readTimeout(0, TimeUnit.SECONDS)` (infinite timeout). `rpc()` wraps `client.newCall(rb.build()).execute()` and `src.readUtf8Line()` in `withTimeout(timeoutMs)`, but blocking OkHttp I/O calls do not respond to coroutine cancellation unless `call.cancel()` is invoked.
- **Impact:** If an MCP server stalls, `withTimeout` cancels the coroutine after `timeoutMs`, but the underlying OkHttp `Call` and `Dispatchers.IO` thread block forever waiting on the socket.
- **Recommendation:** Register `coroutineContext.job.invokeOnCancellation { call.cancel() }` (or use `suspendCancellableCoroutine` / `ensureActive` with `call.cancel()` in `catch`, as done in [`LlamaApi.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/net/LlamaApi.kt#L197-L200)).

#### 9. Scheduled Reminders Do Not Survive Device Reboot
- **Location:** [`AndroidManifest.xml`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/AndroidManifest.xml#L13) and [`DeviceTools.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/tools/DeviceTools.kt#L244-L307)
- **Issue:** `AndroidManifest.xml` requests `android.permission.RECEIVE_BOOT_COMPLETED`, but no `BOOT_COMPLETED` receiver is registered and `ReminderTool` does not persist scheduled reminders in Room or DataStore.
- **Impact:** All reminders scheduled by the assistant are lost when the device restarts, and the `RECEIVE_BOOT_COMPLETED` permission is unused.
- **Recommendation:** Either persist pending reminders in Room and reschedule them in a `BOOT_COMPLETED` receiver, or remove the unused permission if reboot persistence is not intended.

---

### 1.2 Logic & State Defects (Medium Priority)

#### 10. Drawer Date Grouping Misclassifies Conversations Due to 24-Hour Millisecond Division
- **Location:** [`Drawer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Drawer.kt#L283-L295)
- **Issue:** `groupLabel` calculates `val days = ((now.timeInMillis - then.timeInMillis) / 86_400_000L).toInt()` and checks `days < 2 -> "Yesterday"`.
- **Impact:** A conversation from two calendar days ago that is less than 48 hours old (e.g., Monday 11:00 PM viewed on Wednesday 10:00 AM, which is 35 hours = `days == 1`) is grouped under **"Yesterday"** instead of **"Previous 7 days"**. Conversely, a chat with slight positive clock skew from another synced device (`now < then`) also falls into `days < 2` (**"Yesterday"**).
- **Recommendation:** Since `minSdk = 26`, compare `LocalDate` values using `ChronoUnit.DAYS.between(thenDate, today)`.

#### 11. LLM Title Generation Check Uses `_currentId.value != null` Instead of Checking Conversation Existence
- **Location:** [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L1069-L1077)
- **Issue:** `generateTitle` checks `if (!title.isNullOrBlank() && _currentId.value != null) { db.conversations().rename(cid, title.take(80)); pushChat(cid) }`.
- **Impact:**
  - If the user taps "New chat" (`_currentId.value = null`) while the title generation request is in flight, the first conversation (`cid`) silently loses its generated title.
  - Conversely, if the user deletes conversation `cid` and opens a *different* conversation (`_currentId.value != null`), `generateTitle` still attempts to rename and push the deleted `cid`.
- **Recommendation:** Check `if (!title.isNullOrBlank() && db.conversations().get(cid) != null)` instead of `_currentId.value != null`.

#### 12. Changing Only the API Key Does Not Trigger `refreshModels()` via Settings Collector
- **Location:** [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L486-L496)
- **Issue:** The `init` collector only checks `if (s.baseUrl != lastBase) { lastBase = s.baseUrl; refreshModels() }`.
- **Impact:** If the user updates `apiKey` or `serverTools` in Settings and clicks the top-bar/bottom **Save** button (rather than **Save & test**), `s.baseUrl` has not changed, so models and `serverTools` are not refreshed with the new credentials.
- **Recommendation:** Track `s.baseUrl + "|" + s.apiKey + "|" + s.serverTools` (just as `lastDeck` tracks `s.deckBase + "|" + s.deckSession` on line 491).

#### 13. Regex on Multi-Megabyte Base64 Data URLs in `ChatSync.importDataUrl`
- **Location:** [`ChatSync.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/ChatSync.kt#L92-L99)
- **Issue:** `Regex("""^data:(image/[\w+.-]+);base64,([A-Za-z0-9+/=\s]+)$""").find(data)` runs a full-string regex with capture groups over multi-megabyte base64 image payloads during chat sync.
- **Impact:** High CPU and memory allocation spikes (copying the entire base64 string into `groupValues[2]`) during chat sync when conversations contain multiple high-resolution images.
- **Recommendation:** Parse the header prefix with `indexOf(";base64,")` and pass the substring slice to `Base64.decode`.

#### 14. `splitThink` Strips `<think>` Tags Anywhere in Assistant Content
- **Location:** [`ChatRequest.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/ChatRequest.kt#L31-L39) and [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L950-L952)
- **Issue:** `splitThink` searches for `content.indexOf("<think>")` anywhere in `content`.
- **Impact:** If an assistant response explains or quotes `<think>...</think>` tags inside a Markdown code block or mid-paragraph, `splitThink` excises that text from the assistant's message and moves it into the `think` reasoning field.
- **Recommendation:** Only strip `<think>` when it appears at the start of the response (`content.trimStart().startsWith("<think>")`), or ignore matches inside fenced/inline code blocks.

#### 15. SQLite `LIKE` Search Replaces Underscores with Spaces
- **Location:** [`MemoryTools.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/tools/MemoryTools.kt#L68) and [`Dao.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/db/Dao.kt#L84-L85)
- **Issue:** `SearchConversationsTool` sanitizes the SQL `LIKE` query with `q.replace("%", "").replace("_", " ")`, and then checks `m.content.indexOf(q, ignoreCase = true)` on the original `q`.
- **Impact:** Searching for snake_case terms (e.g., `generate_image`) queries SQLite for `"generate image"`, missing messages that contain `generate_image`.
- **Recommendation:** Escape `%`, `_`, and `\` in `Dao.search` using `WHERE content LIKE '%' || :needle || '%' ESCAPE '\'`.

#### 16. Share Intent Handling Edge Cases (`ACTION_SEND`)
- **Location:** [`MainActivity.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/MainActivity.kt#L80-L90)
- **Issue:**
  1. When sharing plain text (`EXTRA_TEXT` without `EXTRA_STREAM`), `handleShare` sets `vm.sharedText.value = it` without calling `vm.newChat()`, pasting the shared text into whatever conversation happens to be open (contrary to [`README.md`](file:///C:/code/NeuralDeck-Proxy/android/README.md#L17): *"Share text or an image from another app straight into a new chat"*).
  2. When sharing an image or file (`EXTRA_STREAM`) while a response is actively streaming, `vm.newChat()` switches `_currentId.value = null` without stopping or detaching the active stream.

---

### 1.3 Security & Performance Opportunities

#### 17. Global Cleartext Traffic & User CA Trust in `network_security_config.xml`
- **Location:** [`network_security_config.xml`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/res/xml/network_security_config.xml#L3-L9)
- **Issue:** `<base-config cleartextTrafficPermitted="true">` with `<certificates src="user" />` applies to all network connections app-wide, including external requests to Brave Search (`api.search.brave.com`), DuckDuckGo, Open-Meteo, and remote HTTPS MCP servers.
- **Recommendation:** Keep `<base-config>` for local/LAN flexibility if required, or document the tradeoff clearly; for tighter security, consider warning users when sending Bearer tokens (`apiKey`, `braveApiKey`, MCP `Authorization` headers) over cleartext `http://` to non-RFC1918/non-`.lan`/non-`.local` hosts.

#### 18. Unencrypted API Keys & Session Cookies Included in Auto-Backup
- **Location:** [`AndroidManifest.xml`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/AndroidManifest.xml#L39) and [`Settings.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/Settings.kt#L55-L61)
- **Issue:** `android:allowBackup="true"` is set without `android:dataExtractionRules` or `android:fullBackupContent` excluding DataStore preferences. `settings_json` stores `apiKey`, `deckSession`, `braveApiKey`, and MCP `headers` in plaintext JSON.
- **Recommendation:** Add `data_extraction_rules.xml` / `backup_rules.xml` to exclude sensitive credentials from cloud backups or store secrets separately using Android Keystore.

#### 19. Missing Composite Index on `messages(conversationId, position)`
- **Location:** [`Entities.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/db/Entities.kt#L51) and [`Dao.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/db/Dao.kt#L53-L81)
- **Issue:** `MessageEntity` only defines `Index("conversationId")`, while every message query sorts or filters by `position` (`WHERE conversationId = :cid ORDER BY position ASC`, `MAX(position)`, `AND position >= :fromPosition`).
- **Recommendation:** Add `Index(value = ["conversationId", "position"])` in the next Room migration.

---

## Part 2: Complete UI/UX & Styling Review

### 2.1 UI/UX Bugs & Interaction Defects

#### 1. Top Bar Hardcodes `"Model"` Instead of Showing the Selected Model's Name
- **Location:** [`ModelPicker.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ModelPicker.kt#L63-L69)
- **Issue:** [`README.md`](file:///C:/code/NeuralDeck-Proxy/android/README.md#L4-L5) describes the layout as *"the model's name in the middle of a quiet top bar"*, but `ModelPickerBar` renders a static `Text("Model")` regardless of which model is selected.
- **UX Impact:** Users cannot tell which model is active in the current conversation without opening the model sheet. When switching between conversations that use different models, there is zero visual feedback in the top bar.
- **Recommendation:** Display `selected?.displayName ?: "Model"` with `maxLines = 1`, `overflow = TextOverflow.Ellipsis`, and a `widthIn(max = 220.dp)` constraint so the top bar remains clean while informing the user.

#### 2. Suggestion Chips and `/image` Chip Place Cursor at the Beginning of the Text Field
- **Location:** [`Composer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Composer.kt#L84-L88), [`Composer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Composer.kt#L136-L143), and [`ChatScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatScreen.kt#L358-L368)
- **Issue:**
  1. Empty-chat suggestion chips (e.g., `"Write a short poem about "`, `"Help me plan "`, `"/image a watercolor of "`, `"Summarize this: "`) are incomplete prompts designed for the user to finish typing.
  2. `Composer` backs its `BasicTextField` with a `String` (`var text by rememberSaveable { mutableStateOf("") }`) rather than a `TextFieldValue`, and does not attach a `FocusRequester`.
  3. When a suggestion chip is tapped (or when the `"Image"` chip toggles `"/image "`), `text` is replaced with the new `String`, but the `BasicTextField` is not focused, the keyboard does not open, and the internal `TextFieldValue` selection defaults to index `0` (the **start** of the text) if the field was not previously focused.
- **UX Impact:** When a user taps `"Write a short poem about "` and then taps the composer to type `"autumn"`, their typing can appear *before* `"Write"` or requires manually tapping the very end of the string and opening the keyboard.
- **Recommendation:** Use `TextFieldValue` with `selection = TextRange(newText.length)` and trigger `focusRequester.requestFocus()` when a suggestion chip fills the composer.

#### 3. Stale UI Copy Refers to a Non-Existent "Wrench in the Top Bar"
- **Location:** [`ToolHelpDialog.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ToolHelpDialog.kt#L51)
- **Issue:** When tools are disabled for the current chat, `ToolHelpDialog` displays:
  > *"Tools are off for this chat; the wrench in the top bar turns them on."*
- **UX Impact:** There is no wrench icon in the top bar; the per-chat tools toggle is the `"Tools"` chip in the bottom composer ([`Composer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Composer.kt#L161)) and the `"Tools for this chat"` item in the account menu ([`ChatScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatScreen.kt#L218-L223)).
- **Recommendation:** Update the text in `ToolHelpDialog.kt` to refer to *"the Tools chip in the composer (or the account menu)"*.

#### 4. Misleading Delete Confirmation Copy in Drawer When Deck Sync is Active
- **Location:** [`Drawer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Drawer.kt#L255-L280)
- **Issue:** All three delete confirmation dialogs in `ConversationDrawer` (`deleting`, `confirmMany`, `confirmAll`) state:
  > *"...and its messages will be removed from this device."*
  However, `ChatViewModel.deleteConversation`, `deleteConversations`, and `deleteAllConversations` ([`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L607-L641)) **also delete the chats from the user's Deck account** when `deckSyncChats` is enabled! (By contrast, `DataPage` in [`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L502) accurately warns *"Every conversation on this device and in your deck account is removed."*).
- **UX Impact:** Users who think they are only clearing local phone storage while keeping their history on the web Deck will accidentally wipe their server-side conversations too.
- **Recommendation:** Pass `syncedWithDeck = deckSignedIn && settings.deckSyncChats` into `ConversationDrawer` and update the confirmation message to mention the deck account when sync is active.

#### 5. Settings Screen Missing `imePadding()` and `navigationBarsPadding()`
- **Location:** [`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L138-L204)
- **Issue:** `SettingsScreen`'s `Scaffold` does not apply `Modifier.imePadding()`, nor does its scrollable `Column` apply `navigationBarsPadding()`.
- **UX Impact:**
  - When typing in text fields near the bottom of a settings page (such as **More about you** in About Me, **Password** in Account, **Custom JSON** or **DRY penalty last N** in Advanced), the software keyboard covers the active input field and the bottom **Save** button.
  - On gesture-navigation or 3-button navigation devices, the bottom of the scroll container sits behind the system navigation bar.
- **Recommendation:** Add `Modifier.imePadding()` to the `Scaffold` in `SettingsScreen` (matching [`ChatScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatScreen.kt#L185)) and include bottom inset padding.

#### 6. Inconsistent "Save" Behavior & Invalid Input Handling in Settings
- **Location:** [`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L120-L188), [`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L647-L670), and [`ToolsSettings.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ToolsSettings.kt#L52-L129)
- **Issue:**
  1. **Mixed immediate vs. draft saving on the Tools page:** Changing individual tool policies (`Off / Ask / Allow`), adding/removing MCP servers, and editing Memories persist **immediately**, whereas changing "Enable tools", "Agentic turns", "Web search provider", "SearXNG URL", "Brave Search API key", or "MCP request timeout" on the exact same page only edits the draft and requires tapping **Save**.
  2. **Invalid numeric inputs silently ignored on Save:** In `NumRow` and `IntRow` ([`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L647-L670)), typing an unparseable value (e.g., `"0.5.1"` or `"abc"`) highlights the field with `isError = true`, but `onChange` is not invoked, so tapping **Save** succeeds, displays `"Saved"`, and silently discards the invalid field's edit.
  3. **No JSON validation on `Custom JSON` or MCP `Headers JSON`:** Invalid JSON in `Custom JSON` ([`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L480)) is accepted without error and silently ignored during requests ([`ChatRequest.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/data/ChatRequest.kt#L167)).
  4. **Draft state lost on configuration change:** `page` uses `rememberSaveable`, while `base`, `draft`, and `askDiscard` use `remember` ([`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L120-L123)).
- **Recommendation:**
  - Make tool policies and MCP server toggles either participate in `draft` or clearly separate immediate actions from form fields.
  - Disable the **Save** button when any `NumRow`, `IntRow`, or JSON `TextRow` has a validation error.

#### 7. Full-Document Markwon Re-Parsing Every 40ms Causes Streaming Jank & Breaks Scroll-Follow
- **Location:** [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L900-L907), [`Markdown.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Markdown.kt#L93-L112), and [`ChatScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatScreen.kt#L146-L148)
- **Issue:**
  1. During streaming, `publish()` emits a new `Streaming` state up to 25 times per second (every 40ms). Each emission appends `" ▍"` and triggers `markwon.setMarkdown(tv, text)` on the `AndroidView(TextView)` for the entire message from the beginning.
  2. For long responses or messages with tables/code blocks, re-parsing and re-laying out the entire `TextView` 25 times/sec on the main thread causes noticeable frame drops.
  3. Because `TextView` measures asynchronously in the Android View pass *after* Compose's `LaunchedEffect(tail)` runs `listState.scrollToItem(itemCount - 1)`, the scroll position can lag one layout pass behind the newly expanded `TextView` height.
- **Recommendation:** Throttle Markdown re-parsing on long messages (e.g., 80–120ms when `content.length > 2000`), or only parse completed block paragraphs with Markwon while rendering the active trailing paragraph in Compose `Text`.

#### 8. `AudioChip` Playback State Not Keyed by URL & Stops When Scrolled Off-Screen
- **Location:** [`Media.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Media.kt#L149-L184)
- **Issue:** `playing`, `loading`, `player`, and `prepared` in `AudioChip(url: String)` use `remember { ... }` without `url` as a key, and `DisposableEffect(Unit)` releases the `MediaPlayer` as soon as the item leaves the `LazyColumn` viewport.
- **Recommendation:** Key the state and `DisposableEffect` on `url` (`remember(url)`, `DisposableEffect(url)`), or hoist audio clip playback into `ChatViewModel` so playback continues smoothly while scrolling the conversation.

---

### 2.2 Styling, Layout & Responsive Issues

#### 9. Horizontal Overflow on 5-Option Effort Pickers (`ModelPicker` & `ChatPage`)
- **Location:** [`ModelPicker.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ModelPicker.kt#L101-L113) and [`SettingsScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/SettingsScreen.kt#L347-L348)
- **Issue:**
  1. In `ModelPickerBar`'s bottom sheet, all 5 `Effort.entries` (`Default`, `Off`, `Low`, `Medium`, `High`) are placed in a single non-scrolling `Row` with `padding(horizontal = 20.dp)`. On 360dp-wide screens or with increased font scale, the trailing chips (`Medium`, `High`) are clipped or squished.
  2. In `Settings → Chat` (`ChatPage`), `SegmentedRow("Reasoning effort", Effort.entries, ...)` squeezes 5 `SegmentedButton`s into a single row (`SingleChoiceSegmentedButtonRow`), causing `"Default"` and `"Medium"` to truncate or wrap awkwardly on smaller phones.
- **Recommendation:** Wrap the `FilterChip`s in `ModelPicker.kt` with `Modifier.horizontalScroll(rememberScrollState())` or `OptIn(ExperimentalLayoutApi::class) FlowRow`, and use `EnumRow` or `FlowRow` of `FilterChip`s for 5+ options in `SettingsScreen.kt`.

#### 10. Drawer Bulk-Selection Mode Not Reset on Drawer Close or Back Gesture
- **Location:** [`Drawer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Drawer.kt#L90-L99) and [`ChatScreen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatScreen.kt#L151)
- **Issue:** When `selecting == true` in `ConversationDrawer`, pressing the system Back button triggers `BackHandler(enabled = drawerState.isOpen)` in `ChatScreen`, which closes the drawer rather than exiting selection mode first, and leaves `selecting = true` when the drawer is reopened later.
- **Recommendation:** Add `BackHandler(enabled = selecting) { stopSelecting() }` inside `ConversationDrawer`, and reset `selecting` when the drawer closes.

#### 11. Touch Targets Smaller Than 48dp Accessibility Minimum
- **Locations:**
  - [`Composer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Composer.kt#L117): Remove attachment `IconButton` is `Modifier.size(24.dp)`.
  - [`Drawer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Drawer.kt#L146): Clear search query `IconButton` is `Modifier.size(28.dp)`.
  - [`MessageItem.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/MessageItem.kt#L222): `SmallAction` buttons (`Copy`, `Regenerate`, `Continue`, `Delete`) are `Modifier.size(36.dp)`.
  - [`Lumen.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Lumen.kt#L87-L95): `AccountCircle` has a `32.dp` touch target.
  - [`Media.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Media.kt#L107-L109) and [`Media.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Media.kt#L182): The `"download"` action is a small `labelSmall` `Text` with `padding(4.dp)` (~20dp tall).
- **Recommendation:** Keep visual icon sizes small while ensuring at least `40.dp–48.dp` touch targets (or `minimumInteractiveComponentSize()`).

#### 12. Deprecated Status Bar & Navigation Bar Color Calls on API 35
- **Location:** [`Theme.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/theme/Theme.kt#L113-L114)
- **Issue:** `window.statusBarColor = Color.Transparent.toArgb()` and `window.navigationBarColor = Color.Transparent.toArgb()` are deprecated in Android 15 (`compileSdk = 35`), and `MainActivity` already calls `enableEdgeToEdge()`.
- **Recommendation:** Remove the deprecated `statusBarColor` / `navigationBarColor` assignments or pass `SystemBarStyle` directly to `enableEdgeToEdge()`.

---

### 2.3 UX Polish & Feature Improvement Opportunities

1. **Code Block Copy & Horizontal Scrolling ([`Markdown.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Markdown.kt#L70-L79)):**
   - Fenced code blocks in Markwon soft-wrap long lines and have no "Copy code" button. Adding a header bar with the language label and a one-tap **Copy** button (or horizontal scrolling for code blocks) would significantly improve developer/coding ergonomics.
2. **Image Lightbox / Viewer Before Downloading ([`Media.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Media.kt#L119-L126) & [`MessageItem.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/MessageItem.kt#L121-L141)):**
   - Tapping a generated image currently downloads it to `Downloads` and launches an external viewer intent every time, while tapping a user-attached image in `AttachmentStrip` does nothing. Adding an in-app pinch-to-zoom image dialog with a **Download** / **Share** button avoids duplicate downloads and lets users inspect attached photos.
3. **Preserve or Edit Voice Transcript in Composer ([`Composer.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/Composer.kt#L125-L144) & [`ChatViewModel.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ChatViewModel.kt#L248-L256)):**
   - While listening (`VoiceState.Listening`), the composer hides `BasicTextField` and auto-sends as soon as speech ends, leaving any previously typed draft text stranded in `Composer`. Allowing users to either dictate into the text field or clearing/merging draft text cleanly prevents accidental loss of typed context.
4. **Read-Aloud Action on Any Assistant Message ([`MessageItem.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/MessageItem.kt#L203-L212)):**
   - The app already has a full server + phone TTS pipeline in `Voice.kt`, but it only reads replies when the user asked via the microphone (`voiceTurn == true`). Adding a speaker `SmallAction` button alongside `Copy`, `Regenerate`, and `Delete` under assistant messages would let users listen to any reply on demand.
5. **Show Audio/Video Capability Icons in Model Picker ([`ModelPicker.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/ui/ModelPicker.kt#L131-L139)):**
   - `ModelCaps` already parses `audio` and `video` modalities ([`ModelInfo.kt`](file:///C:/code/NeuralDeck-Proxy/android/app/src/main/java/com/neuraldeck/chat/net/ModelInfo.kt#L89)), so `CapIcons` can display `Icons.Outlined.GraphicEq` / `Icons.Outlined.Videocam` when present.


---

# NeuralDeck-Proxy Backend, Tools & Web UI — Comprehensive Code & UI/UX Review

**Scope:** Python backend (`neuraldeck/`), OpenAI-compatible proxy (`neuraldeck/proxy.py`), Deck API & process supervisor (`neuraldeck/deck.py`, `neuraldeck/launcher.py`, `neuraldeck/services.py`), built-in agent & coding sandbox tools (`neuraldeck/tools.py`, `neuraldeck/coding.py`, `neuraldeck/sandbox/`), scheduled tasks (`neuraldeck/scheduler.py`), authentication & persistence (`neuraldeck/users.py`, `neuraldeck/chats.py`, `neuraldeck/tokens.py`), Web SPA (`neuraldeck/static/`), packaging (`pyproject.toml`, `requirements.txt`, `install.*`, `scripts/`), and documentation builder (`docs/build.py`).

---

## Part 3: Core Code Review (Backend, Proxy, Tools & Packaging)

### 3.1 Critical & High-Severity Bugs / Security Defects

1. **MCP Relay SSRF Bypass & Cross-User Global State Collision (`neuraldeck/deck.py`)**
   - **Locations:** [`_mcp_allowed`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/deck.py#L1218), [`mcp_register`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/deck.py#L1228-L1242), [`mcp_relay`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/deck.py#L1245-L1271)
   - **Issue A (SSRF to Loopback & Internal Services):** `mcp_register` only blocks `host.startswith("169.254.")` or `host in ("metadata.google.internal",)` via string matching instead of calling [`tools._check_public(url)`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L317-L345). Any user with basic `chat` view access can register `http://127.0.0.1:8081/...`, `http://localhost:8188/...`, `http://[::1]:...`, private LAN hosts (`192.168.x.x`, `10.x.x.x`), or alternative IP encodings of cloud metadata (`http://0xa9fea9fe/`), and then send arbitrary `GET`/`POST`/`DELETE` requests through `/api/mcp` to internal services (llama-server, whisper, ComfyUI, or admin-only local endpoints) bypassing Deck view/role permissions.
   - **Issue B (Cross-User State Wipe):** `_mcp_allowed` is a single module-level `set` that is cleared and overwritten (`_mcp_allowed.clear(); _mcp_allowed.update(ok)`) on every `POST /api/mcp/servers`. In a multi-user setup, User B opening Chat or modifying MCP servers wipes User A's registered MCP servers, causing User A's active MCP calls to fail with `403`.

2. **SSRF Redirect Bypass in `fetch_url` and `_client()` (`neuraldeck/tools.py`)**
   - **Locations:** [`_client`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L309-L310), [`_check_public`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L317-L345), [`fetch_url`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L569-L586)
   - **Issue:** `_check_public(url)` validates only the initial URL before the request is made, while `_client()` constructs `httpx.Client(..., follow_redirects=True)`. If a model or prompt-injected page causes `fetch_url` to request a public URL that responds with a `301`/`302` redirect to `http://127.0.0.1:8770/...`, `http://169.254.169.254/...`, or a private LAN resource, `httpx` follows the redirect automatically without re-running `_check_public` on the redirect target.
   - **Recommendation:** Disable automatic redirects (`follow_redirects=False`) or attach an `httpx` event hook / manual redirect loop that validates every `Location` target with `_check_public` and pins the resolved IP.

3. **Docker Sandbox Host-Network / Redirect Exposure (`neuraldeck/coding.py`, `neuraldeck/sandbox/browser/browse.py`)**
   - **Locations:** [`_docker_run`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/coding.py#L118-L162), [`git`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/coding.py#L566-L621), [`browse.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/sandbox/browser/browse.py#L22-L64)
   - **Issue:** When `_docker_run(..., net=True)` runs (`install_packages`, `git clone/fetch/pull/push`, `browse`), it uses `--network bridge`. From inside Docker's default bridge network, the host machine is reachable via the bridge gateway (`172.17.0.1` or `host.docker.internal`), where `DECK_PORT` (`0.0.0.0:8770`), `PROXY_PORT` (`0.0.0.0:8080`), and `llama-server` ports are listening:
     - In `git` ([`coding.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/coding.py#L583-L603)), `_check_public(url)` only checks the initial `clone` URL; `git clone` follows HTTP redirects to internal IPs, and subsequent `git pull` / `git fetch` / `git push` runs with `net=True` without checking the remote URL stored in `.git/config` (which user code inside the workspace can modify via `write_file` or `run_shell`).
     - In `install_packages` ([`coding.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/coding.py#L406-L433)), `pip install` or `npm install` runs with `--network bridge`, and although `--no-build-isolation` is passed to `pip`, malicious package URLs or git dependencies are only blocked by a regex (`^[A-Za-z0-9][A-Za-z0-9._\[\],<>=!~-]{0,120}$`).
     - In [`browse.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/sandbox/browser/browse.py#L36-L41), `allowed(url)` resolves DNS in Python (`socket.getaddrinfo`) and caches `_dns[host] = True`, after which Chromium resolves DNS independently (vulnerable to DNS rebinding to `127.0.0.1` / `172.17.0.1`).

4. **Account Lockout DoS & Unbounded Failure Map in Authentication (`neuraldeck/users.py`)**
   - **Locations:** [`_fails`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/users.py#L42-L43), [`authenticate`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/users.py#L257-L277)
   - **Issue:**
     - `_fails` tracks failed login timestamps per username (`name`) rather than per `(username, client_ip)`. Any unauthenticated network client can permanently lock out the `admin` account for all legitimate administrators simply by sending 10 failed login requests for `"admin"` every 10 minutes (`LOCK_WINDOW = 600`).
     - `_fails` is read and mutated outside `_lock` at L259–276, creating a data race under concurrent requests, and entries for random nonexistent usernames are never evicted unless the same username is queried again (unbounded memory growth).

5. **Windows Path Separator Bug Breaks `workspace_list` Subdirectory Filtering (`neuraldeck/coding.py`)**
   - **Location:** [`workspace_list`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/coding.py#L228-L250)
   - **Issue:** Line 236 builds `files` using `str(p.relative_to(project))`, which uses backslashes (`\`) on Windows. Line 240–242 then filters subdirectories with `rel = str(base.relative_to(project))` and `p == rel or p.startswith(rel + "/")` (hardcoded forward slash `"/"`). On Windows, calling `workspace_list` with any `path` argument fails to match any nested files (`p.startswith(rel + "/")` is always `False`) and returns an empty `files` list.
   - **Recommendation:** Use `.as_posix()` on `Path.relative_to(...)` throughout `coding.py` (L236, L240, L273, L319, L347, L490, L543, L616, L640).

---

### 3.2 Medium-Severity Bugs & Functional Defects

6. **Settings Schema Group Case Typo Creates Orphan Section (`neuraldeck/settings.py`)**
   - **Location:** [`SCHEMA`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/settings.py#L102-L104), [`GROUPS`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/settings.py#L291)
   - **Issue:** `extra_llama_args` specifies `"group": "Launch defaults"` (lowercase `d`), whereas all other launch default fields (L80–100) use `"group": "Launch Defaults"` (uppercase `D`). Because `GROUPS` is derived via `list(dict.fromkeys(f["group"] for f in SCHEMA))`, the Settings UI renders a separate orphan `"Launch defaults"` card at the bottom of the page containing only `Extra llama-server args`.

7. **Missing Package Data & Out-of-Sync `requirements.txt` (`pyproject.toml`, `requirements.txt`, `scripts/neuraldeck.*`)**
   - **Locations:** [`pyproject.toml`](file:///C:/code/NeuralDeck-Proxy/pyproject.toml#L15-L42), [`requirements.txt`](file:///C:/code/NeuralDeck-Proxy/requirements.txt#L1-L7), [`scripts/neuraldeck.ps1`](file:///C:/code/NeuralDeck-Proxy/scripts/neuraldeck.ps1#L44), [`scripts/neuraldeck.sh`](file:///C:/code/NeuralDeck-Proxy/scripts/neuraldeck.sh#L23)
   - **Issue A (Missing Browser Sandbox Files in Wheel):** `pyproject.toml` sets `neuraldeck = ["static/*", "sandbox/*"]`. Glob `"sandbox/*"` does not match files inside the subdirectory `neuraldeck/sandbox/browser/` (`Dockerfile` and `browse.py`). Non-editable wheel builds will fail when building the `neuraldeck-browser:local` image for the `browse` tool.
   - **Issue B (`requirements.txt` Missing Document/Data Dependencies):** `requirements.txt` omits `markdown`, `fpdf2`, `python-docx`, `openpyxl`, `pyyaml`, `jmespath`, and `jsonschema` (which are declared in `pyproject.toml`). Because `scripts/neuraldeck.ps1` and `scripts/neuraldeck.sh` run `pip install -r requirements.txt`, users starting NeuralDeck via the helper scripts cannot use `create_document`, `create_spreadsheet`, or `json_yaml`.

8. **ComfyUI Workflow Template String Escaping Bug (`neuraldeck/tools.py`)**
   - **Location:** [`generate_image`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L1414-L1418)
   - **Issue:** When substituting `{prompt}` or `{negative}` inside a ComfyUI workflow JSON template:
     ```python
     text = text.replace(k, v.replace('"', '\\"'))
     wf = json.loads(text)
     ```
     If `prompt` or `negative` is embedded within a larger template string and contains a newline (`\n`), carriage return (`\r`), tab (`\t`), or backslash (`\`), `v.replace('"', '\\"')` leaves those characters unescaped, causing `json.loads(text)` at L1418 to throw `json.JSONDecodeError`. Use `json.dumps(v)[1:-1]` instead.

9. **`generate_image(source_image="last")` Always Fails in Scheduled Tasks (`neuraldeck/tools.py`, `neuraldeck/scheduler.py`)**
   - **Locations:** [`_source_image`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L1286-L1291), [`_run_task`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/scheduler.py#L228-L246)
   - **Issue:** The tool schema for `generate_image` explicitly instructs the LLM: *"Pass 'last' to use the most recent image in the conversation, 'attached' for the latest image the user sent, 'generated' for the latest image this tool made"*. However, `_source_image` in `tools.py` immediately raises `ToolError("there is no image in this chat to start from: attach one or generate one first")` for those keywords, relying on the browser frontend (`chatRunDeck` in `index.html`) to rewrite `source_image` before calling `/api/tools/run`. When `scheduler.py` executes multi-turn tool calls server-side (e.g., generating an image in turn 1 and refining it with `source_image="last"` in turn 2) or when the Android app calls `/api/tools/run`, nothing rewrites `source_image` and the call fails.

10. **Changing `sd_url` in Settings Does Not Restart the Proxy (`neuraldeck/settings.py`, `neuraldeck/proxy.py`)**
    - **Locations:** [`settings.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/settings.py#L230-L234), [`proxy.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/proxy.py#L54)
    - **Issue:** `proxy.py` binds `SD_ENDPOINT = config.SD_ENDPOINT` once at process startup (for `/v1/images/generations`), while `settings.py` defines `sd_url` without `restart="proxy"` (unlike `whisper_url` and `tts_url` which both specify `restart="proxy"`). Updating `sd_url` in Settings updates `tools.py` (which reads `config.SD_ENDPOINT` dynamically), but leaves the OpenAI-compatible proxy's `/v1/images/generations` pointing at the old URL until the proxy is manually restarted.

11. **`/api/restart` Issues on Windows & Hardcoded `"http://HOST:..."` (`neuraldeck/deck.py`)**
    - **Location:** [`api_restart`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/deck.py#L678-L699)
    - **Issue:**
      - Line 698 returns `"url": f"http://HOST:{config.DECK_PORT}/"` with the literal string `"HOST"`.
      - Line 693 calls `os.execv(sys.executable, argv)`. On Windows, Python's `os.execv` does not replace the current process in-place; it spawns a new child process and immediately exits the current process, which frequently races on the listening socket (`DECK_PORT`) before the old process releases the port.

12. **`gguf.py` Unbounded Memory Read & Unsigned Check on Signed Header Type (`neuraldeck/gguf.py`)**
    - **Location:** [`_read_str`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/gguf.py#L22-L24), [`read_gguf_info`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/gguf.py#L60-L63)
    - **Issue:**
      - `_read_str` reads an 8-byte `uint64` length `n` and immediately executes `f.read(n)`. If a corrupt or partially written `.gguf` file has garbage in a string length field, `f.read(n)` attempts to allocate gigabytes of memory. Cap `n` (e.g., `if n > 10_000_000: return None`).
      - Line 61 checks `int.from_bytes(val, "little") > 0` for `*.nextn_predict_layers` without `signed=True` when `vtype` is signed (`int8`/`int16`/`int32`/`int64`), treating `-1` (`0xFFFFFFFF`) as `> 0` (`mtp = True`).

---

### 3.3 Low-Severity Issues & Code Improvement Opportunities

13. **Streaming `multipart/form-data` Proxy Buffering (`neuraldeck/proxy.py`)**
    - **Location:** [`audio_transcriptions`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/proxy.py#L1050-L1064), [`audio_translations`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/proxy.py#L1068-L1081)
    - **Issue:** `raw = await request.body()` buffers the entire multipart upload into memory before checking `len(raw) > MAX_UPLOAD_BYTES`. If a client uploads a multi-gigabyte file without a `Content-Length` header (chunked transfer), the proxy reads the entire stream into RAM before rejecting it with `413`. Reading via `request.stream()` with a running byte counter would bound memory usage.

14. **Duplicate Helper Implementations Across Modules (`neuraldeck/`)**
    - `_fmt_hms` is duplicated in [`procs.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/procs.py#L19-L25) and [`services.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/services.py#L345-L350).
    - `gpu_vram_free_mb` / `nvidia-smi` parsing is implemented separately in [`launcher.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/launcher.py#L533-L547) and [`sysinfo.py`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/sysinfo.py#L126-L185).

---

## Part 4: Web Dashboard, Lumen Web Chat & Docs — UI/UX Review

### 4.1 Frontend Functional Bugs & UX Defects

1. **Shared Browser IndexedDB Migration Leaks Chats Across Users (`neuraldeck/static/index.html`)**
   - **Location:** [`chatMigrateLocal`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L4579-L4597)
   - **Issue:** When `chatShow()` runs, `chatMigrateLocal()` reads all conversations from the browser's `neuraldeck-chat` IndexedDB store and uploads them to the currently logged-in account (`PUT /api/chats/<id>`), then clears IndexedDB. While the comment notes this is intentional one-time migration, if a non-admin or guest user happens to be the first to log in on a shared workstation after an upgrade, they silently absorb all previously saved local conversations from that browser into their account.

2. **Markdown Renderer & Inline Parser Edge Cases (`neuraldeck/static/index.html`)**
   - **Locations:** [`mdInline`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L4837-L4854), [`mdBlocks`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L4869-L4935)
   - **Issues:**
     - **Control Character `\u0000` Collision Risk:** `mdInline` uses `\u0000${index}\u0000` as its stash placeholder token after stripping `\u0000`. That is safe against XSS (since stashed HTML is generated internally), but because `mdInline` runs `mdEmph(escH(s))` on the remaining string, any markdown link whose URL contains `__` or `**` (e.g. `https://en.wikipedia.org/wiki/__init__` if not matched by the link regex due to parentheses like `https://en.wikipedia.org/wiki/Python_(programming_language)`) gets broken at the closing `)` (`[^\s)"<>]+` stops at the first `)`), leaving the trailing `)` outside the `<a>` tag and corrupting balanced Wikipedia/MSDN URLs!
     - **CDN Dependency in Air-Gapped / Local-First Deployments:** [`mdMath`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L4822-L4836) and [`loadPdfjs`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L5793-L5802) load KaTeX (`0.16.11`) and `pdf.js` (`3.11.174`) from `https://cdnjs.cloudflare.com/...` without Subresource Integrity (`integrity="..."` / `crossorigin="anonymous"`). In offline/LAN-only setups (the primary target audience of a local LLM proxy), attaching a PDF fails with `"couldn't load the PDF reader (pdf.js) from cdnjs"` and LaTeX math falls back to raw TeX strings.

3. **Service Worker Caching Strategy Does Not Cache Any Assets (`neuraldeck/static/sw.js`)**
   - **Location:** [`sw.js`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/sw.js#L1-L5)
   - **Issue:** `sw.js` only registers `install` (`skipWaiting()`) and `activate` (`clients.claim()`) listeners without a `fetch` handler or static asset cache. While this satisfies Chrome's minimal PWA install heuristic on some versions, if the deck is temporarily restarting or unreachable on mobile, the installed PWA shows the browser's raw network error screen instead of a styled offline/reconnecting shell.

4. **Inline Event Handlers & Missing Keyboard/Screen-Reader Semantics in Dynamic Tables (`neuraldeck/static/index.html`)**
   - **Locations:**
     - **Model Library Rows ([`renderModelLibrary`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L2540-L2635)):** Clickable `.ml-cat-hdr` headers (L2597) and `.hf-row` items (L2920) use `<div class="ml-cat-hdr" onclick="mlToggleCat(...)">` and `<div class="hf-row" onclick="hfPickResult(...)">` without `role="button"`, `tabindex="0"`, or keyboard (`Enter`/`Space`) handlers, making the Model Library categories and HuggingFace search results inaccessible to keyboard-only users.
     - **Toast Action Buttons ([`toast`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L1974-L1997)):** When a chat or message is deleted, an undo toast appears (`toast("deleted ...", "", {action: ...})`) for only `4500ms`, and the Undo button inside `#toasts` (`aria-live="polite"`) is not focused or announced with a keyboard shortcut, making it difficult for keyboard and screen-reader users to trigger "Undo" before it disappears.

5. **Mobile / Responsive Layout & Styling Friction (`neuraldeck/static/index.html`)**
   - **Dashboard Drag-and-Drop Grid on Touch Devices ([`index.html`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L2000-L2090)):** Dashboard panels use HTML5 Drag and Drop (`draggable="true"`, `dragstart`/`dragover`/`drop` on `.panel-grip`), which does not fire on mobile touchscreens (iOS Safari / Android Chrome) and provides no keyboard alternative for reordering or resizing panels.
   - **Wide Tables in Settings & Help Dialogs:** In `#cs-dialog` (`Tools` section table, L5733) and `#help-dialog` (`.help-tbl`, L5502), tables with 3 columns (`Tool`, `Description`, `Status/Checkboxes`) can overflow horizontally on narrow `360px` viewports when tool names or descriptions are long. Adding `overflow-x: auto` wrappers or stacking columns below `520px` would prevent horizontal clipping.
   - **Color Contrast of `.sub` Muted Text:** `--muted: #64748b` on `--panel: #111827` has a contrast ratio of ~`4.0:1`, and at `9px`–`10px` font sizes (`.pill`, `.stat .k`, `.srv-sub`, `.lm-disclaimer`) falls below WCAG AA (`4.5:1` for small text). Lightening `--muted` slightly in dark mode (e.g., `#7c8ea6` or `#8b9bb4`) will significantly improve legibility on low-brightness displays.

6. **Login Page UX Polish (`neuraldeck/static/login.html`)**
   - **Location:** [`login.html`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/login.html#L65-L120)
   - **Issue:** The login page hardcodes dark-only colors (`#0a0e17`) without respecting the user's saved theme (`localStorage.getItem("nd-theme")`) or `prefers-color-scheme: light`, causing a bright-to-dark flash when signing in/out from the light-themed dashboard or Lumen chat. Additionally, there is no "Show/Hide password" toggle button on the password/setup inputs.

---

## Summary Matrix of New Findings (Backend & Web)

| Area | Severity | Category | Key Location | Summary |
| :--- | :--- | :--- | :--- | :--- |
| **Deck MCP Relay** | **Critical** | Security (SSRF & State) | [`deck.py:1218-1271`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/deck.py#L1218-L1271) | `/api/mcp/servers` allows loopback/LAN URLs (bypassing `tools._check_public`) and shares a single global `_mcp_allowed` set across all users. |
| **Web Tools (`fetch_url`)** | **High** | Security (SSRF Redirect) | [`tools.py:309-345`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L309-L345) | `httpx.Client(follow_redirects=True)` follows HTTP `302` redirects from public URLs to `127.0.0.1` / `169.254.169.254` without re-checking `_check_public`. |
| **Coding / Browser Sandbox** | **High** | Security (Container Net) | [`coding.py:128,583`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/coding.py#L128) | `net=True` uses Docker `--network bridge` (can reach host `0.0.0.0` services via bridge gateway); `git pull/fetch` does not re-verify `.git/config` remote URLs. |
| **Auth (`authenticate`)** | **High** | Security / Availability | [`users.py:42,257-277`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/users.py#L257-L277) | Lockout is keyed by username instead of `(username, IP)` (allowing trivial DoS of `admin`), mutated outside `_lock`, and never evicts random usernames. |
| **Coding (`workspace_list`)** | **High** | Windows Bug | [`coding.py:236-242`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/coding.py#L236-L242) | Uses `str(p.relative_to(project))` (`\` on Windows) with `p.startswith(rel + "/")`, returning empty file lists for subdirectories on Windows. |
| **Settings Schema** | **Medium** | UI / Config Bug | [`settings.py:102-104`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/settings.py#L102-L104) | `"Launch defaults"` (lowercase `d`) vs `"Launch Defaults"` creates a duplicate orphan group in Settings UI. |
| **Packaging** | **Medium** | Build / Install Bug | [`pyproject.toml:42`](file:///C:/code/NeuralDeck-Proxy/pyproject.toml#L42), [`requirements.txt`](file:///C:/code/NeuralDeck-Proxy/requirements.txt) | `sandbox/browser/*` omitted from wheel `package-data`; `requirements.txt` missing `fpdf2`, `python-docx`, `openpyxl`, `markdown`, `pyyaml`, `jmespath`, `jsonschema`. |
| **ComfyUI Image Tool** | **Medium** | Runtime Bug | [`tools.py:1414-1418`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L1414-L1418) | `v.replace('"', '\\"')` fails to escape newlines/backslashes in prompts, breaking `json.loads(text)`. |
| **`generate_image` (`_source_image`)** | **Medium** | Tool Defect | [`tools.py:1290-1291`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/tools.py#L1290-L1291) | `"last"` / `"attached"` / `"generated"` relies on browser JS rewrite and always fails in `scheduler.py` or non-web clients. |
| **Proxy (`sd_url` setting)** | **Medium** | Config Sync Bug | [`settings.py:230-234`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/settings.py#L230-L234) | `sd_url` is missing `restart="proxy"`, leaving `/v1/images/generations` on the old `SD_ENDPOINT` until manual restart. |
| **Deck (`/api/restart`)** | **Medium** | Windows Bug | [`deck.py:678-699`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/deck.py#L678-L699) | `os.execv` on Windows spawns asynchronously and races on `DECK_PORT`; response contains literal `"http://HOST:..."`. |
| **GGUF Parser** | **Low** | Robustness Bug | [`gguf.py:22-24,61`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/gguf.py#L22-L24) | Unbounded `f.read(n)` on corrupt string length; unsigned check on potentially signed `nextn_predict_layers`. |
| **Web Chat Migration** | **Medium** | Privacy / Multi-user Bug | [`index.html:4579-4597`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L4579-L4597) | `chatMigrateLocal()` imports shared browser IndexedDB chats into whichever account opens Chat first. |
| **Web Markdown & CDN** | **Low** | UX / Offline Defect | [`index.html:4822,4851,5794`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L4822) | Parentheses in Markdown URLs truncate links early; `pdf.js` and `KaTeX` require internet access to `cdnjs.cloudflare.com` (no SRI, fails offline). |
| **Web Accessibility & Mobile** | **Low** | UI / A11y Polish | [`index.html:2597,2920`](file:///C:/code/NeuralDeck-Proxy/neuraldeck/static/index.html#L2597) | Non-button `onclick` divs lack keyboard focus/roles; touch devices cannot drag-reorder dashboard panels; `--muted` contrast is low at `9px–10px`. |
