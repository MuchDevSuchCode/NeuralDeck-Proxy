# Lumen (NeuralDeck for Android)

Lumen is a native Android chat client for the NeuralDeck proxy and deck,
written in Kotlin and Jetpack Compose and laid out like the Gemini app: the
model's name in the middle of a quiet top bar, your messages in soft rounded
bubbles, replies as plain text under Lumen's spark, and a rounded composer
with Tools and Image toggles. One light theme and one dark theme, nothing
else. All inference is local: the app talks straight to the proxy's
OpenAI-compatible API on your LAN, so nothing leaves your network.

## What it does

- Conversations in a drawer with a search pill, grouped by day. Each row has a ⋮ menu (long-press works too) with Pin, Rename, Share as Markdown and Delete; the ⋮ next to the search field opens a selection mode for bulk pin/unpin and delete, and a Delete all chats entry. Stored on the device in Room.
- Streaming replies as plain text under the spark, with Markdown: headings, lists, tables, code blocks, links, task lists. An empty chat greets you by your deck account name and offers suggestions that fill the composer.
- Thinking models: a collapsible "Thinking…" block streams the reasoning; a reasoning-effort picker (Default/Off/Low/Medium/High) sets `enable_thinking` and `thinking_budget_tokens` as the web UI does.
- A "Model" label in the top bar opens the model sheet, with quantization, parameter count, context size and capability icons (vision, reasoning, tools) read from `/v1/models` and `/props?model=`.
- Attachments: photos (downscaled, sent as `image_url` parts to vision models) and text files (sent inline as fenced blocks). Share text or an image from another app straight into a new chat.
- Edit a message and resend, regenerate, continue, copy, delete, stop.
- Generation statistics under each reply (tokens, tok/s, prompt speed, duration), from llama.cpp timings or estimated when the backend has none.
- Settings mirror the web UI: server address and API key, system message, titles (first line or model-generated), display options, every sampling and penalty parameter (blank = server default, shown as a placeholder), developer options (reasoning parsing, exclude reasoning from context, custom JSON).
- Light and dark themes in the Gemini manner (Settings → General → Theme: System, Light, Dark): neutral grey surfaces, blue as the one accent, no borders, large radii.
- Tool calling, with the web UI's agentic loop (stream, run the calls, stream again, up to "Agentic turns" rounds). Each call shows as a row with its status, expandable to the arguments and result; tools set to Ask show Allow / Always / Deny buttons in the chat. Tools are only sent to models whose chat template supports them. The Tools chip under the composer turns tools off for one chat; the account circle in the top bar opens the tool help panel (what is on, every tool by source, what each one needs) and Sign in…, which asks Username (a deck account) or Token (a proxy auth token, saved as the API key and tested on the proxy at once).
- Voice: the microphone in the composer listens with the phone's speech recogniser, sends what you said, and reads the reply back. The reading voice is the deck's text-to-speech model through the proxy's `/v1/audio/speech` (rendered a sentence group at a time while the previous one plays, any voice from `/v1/audio/voices`, adjustable speed) and falls back to the phone's own engine, whose best installed voice is picked unless you choose one. Settings → Voice also starts and stops the deck's speech server (Kokoro in Docker when the deck has no `tts_cmd`); with hands-free turns on it listens again after each spoken reply, and saying nothing ends the run. Lumen registers as a digital assistant, so once it is picked under the phone's default apps the assistant gesture (or a headset's voice key) opens it listening; an App Actions file answers "Hey Google, search for … on Lumen", which Google only honours for a build it knows (a Play listing, or the App Actions test tool).
- Live: a full-screen spoken conversation like Gemini Live, from the waveform button that replaces Send while the composer is empty. Lumen listens, speaks each sentence as the reply streams in (the server voice renders the next sentence while one plays), and listens again; tap anywhere or start talking to cut it short (talk-over detection uses the microphone level through the echo canceller, and can be turned off under Settings → Voice). Two silent listens in a row pause it.
- An overlay instead of the full app: with Lumen as the digital assistant, the assistant gesture opens a sheet over the app in use, listening, with the screen's text (and a screenshot, for a model that sees pictures) attached to the first question by itself; it shows above the composer and can be removed, and "Add this screen" brings it back (Android's "Use text from screen" and "Use screenshot" must be on). The sheet has Live, Open in Lumen and Close; its chat is saved like any other. Lumen also names a speech recogniser, as Android requires of an assistant; it hands every request to the phone's own recogniser, so dictation elsewhere keeps working.
- A quick-settings tile ("Ask Lumen") and a home-screen widget (type, speak, or Live) open the same sheet.
- On the lock screen the gesture, tile and widget open the sheet without unlocking (Settings → Voice → Use on the lock screen). Those chats run with tools off, and Open in Lumen asks for the unlock first.
- Code blocks are drawn as cards with their language, a Copy button and sideways scrolling.
- Follow-up suggestions: after a typed reply, three short next questions appear under it; a tap sends one (one small extra request, Settings → Chat).
- Chats can be favorited (listed first, under Favorites, on the phone and in the web chat) and locked, which blocks deleting them, one at a time or with Delete all; both flags sync with the deck account. The drawer's list ends in a Delete all button with a confirmation that says how many locked chats stay.
- Reminders set by the assistant are kept in a file and re-armed after a reboot. The notification has Snooze 10 min and Dismiss buttons.
- About me (Settings → About me): a preferred name, pronouns, birthday, home address, occupation and anything else, all optional; whatever is filled in is added to the system message so the model can use it, and the name is the greeting on a new chat. Settings is a hub of pages: About me, Account (proxy and deck), Chat, Voice, Tools, Appearance, Advanced (sampling, penalties, raw request options) and Data. Each page is a form: edits wait in a draft until Save (in the top bar or at the bottom), Back asks about unsaved changes, and only the fields the page changed are written, so a sign-in or a tool switch made meanwhile is kept. The birthday comes from a calendar picker, pronouns and photo size from a menu, speeds and turn counts from sliders, small choices from segmented buttons, and "Use my location" fills the address from where the phone is.
- The deck itself (Settings → Account): sign in with a dashboard account and the app gets the deck's built-in tool pack, image generation with a live preview, documents and files as download chips, and chats kept per account. See "The deck" below.

## The deck

The dashboard is the second server the app talks to (the proxy is the first). Its address defaults to the proxy's host on port 8770, or to the proxy address itself when that has no port (one ngrok URL serving both). Sign in with a dashboard account; the session cookie is kept until it expires or you sign out, and a deck with `deck_auth=false` needs no account.

Signed in, the app gets:

- **The deck's tool pack**, run on the deck so API keys and files stay there: `get_datetime`, `get_weather`, `web_search` and `news` (Brave or SearXNG), `fetch_url`, `wikipedia`, `calculate`, `unit_convert`, `currency`, `run_python` (Docker sandbox), `read_github`, `search_chats`, `list_documents` / `search_documents` / `read_document`, `create_document` (PDF, Word, HTML, Markdown, text), `create_spreadsheet`, `write_file`, `deck_status` / `list_models` / `launch_model` / `stop_model` / `benchmark` (by view access), `generate_image`, `speak`, `schedule_task` / `list_tasks` / `cancel_task`, `home_assistant` and `send_email`. The deck only offers the ones it has set up; the help panel lists the rest with what they need. A deck tool with the same name as a phone tool (web search, weather, fetch, calculate) takes its place; set it to Off to fall back to the phone's. Tools that act (launch or stop a model, benchmark, Python, scheduled tasks, Home Assistant, email) ask first.
- **Image generation**: the model calls `generate_image`, or `/image <prompt> [--size WxH] [--seed N] [--neg text] [--from last|attached|generated] [--strength 0.6]` sends your exact words to sd-server with no model in between. While it renders, the tool card shows sd-server's latent preview sharpening up with a step counter. Attach a photo and ask for a cartoon of it (or `/image … ` with the photo attached) for img2img; a text-only model is told the picture is there so it can pass it to the tool. The finished picture shows under the tool card unless the reply embeds it; a tap downloads it.
- **Documents and files**: ask for a PDF, a Word document, a spreadsheet or a CSV and the reply carries a download chip (and the file link in the text); tapping saves it to Downloads and opens it. Clips from `speak` get a play button.
- **Chats on the deck**: with "Keep chats on the deck" on, conversations are mirrored with your account in the shape the web Chat tab saves, so a chat started on the phone shows up in the browser and the other way round, and the deck's scheduled tasks land in the drawer. Newer wins; a chat deleted in one place goes in the other. Sync runs at sign-in, when the app comes to the front, from the drawer's status row, and after every change.

The proxy needs a token once any exists (deck Settings → Proxy Auth Tokens); paste it as the API key under Settings → Server.

## Tools

Settings → Tools lists every tool with an Off / Ask / Allow switch. The defaults let harmless, read-only tools run silently and make anything that acts on the phone or reads private data ask first. Android runtime permissions (location, calendar, contacts, notifications) are requested the first time a tool needs them.

| Group | Tools | Default |
| --- | --- | --- |
| NeuralDeck | the deck's tool pack, when signed in (see "The deck") | Allow; acting tools Ask |
| Web | `web_search` (DuckDuckGo, or SearXNG / Brave with a key), `fetch_url` (readable text from any page, paged) | Allow |
| Utilities | `get_current_datetime`, `calculate` (safe expression evaluator), `run_javascript` (the web UI's sandbox: a WebView with no network), `get_weather` (Open-Meteo, no key) | Allow |
| Memory | `remember`, `list_memories`, `search_conversations` (earlier chats on the device) | Allow |
| | `forget` | Ask |
| Device | `get_device_status`, `copy_to_clipboard` | Allow |
| | `get_location`, `open_url`, `open_app`, `open_map` (show or navigate), `set_alarm`, `set_timer`, `schedule_reminder` (a notification from this app), `read_clipboard`, `set_flashlight` | Ask |
| Communication | `dial_phone`, `compose_sms`, `compose_email`, `share_text` (each opens the app with everything filled in; the user sends) | Ask |
| Calendar & contacts | `list_calendar_events`, `create_calendar_event` (opens the calendar editor), `search_contacts` | Ask |
| llama-server built-in | whatever `GET /tools` lists when llama-server runs with `--tools` | Allow |
| MCP servers | every tool each configured Streamable HTTP server exports | Ask |

Memories saved with `remember` are listed in the system message of every conversation (Settings → Tools → Memories to view, add or delete them). "Tell the model today's date" adds the local date (date only, never the time) to the system message so the model does not have to ask. Keeping the time out matters: the system message is the start of every prompt, and llama.cpp reuses its cached prefix only while that start is byte-identical, so a clock there would force a full re-read of the conversation on every message. The `get_current_datetime` tool covers the time.

## Build and run

Requirements: Android Studio or the command-line SDK (compileSdk 35), JDK 17.

```
cd android
./gradlew :app:assembleDebug
adb install -r app/build/outputs/apk/debug/app-debug.apk
```

On Windows use `gradlew.bat`. `local.properties` must point `sdk.dir` at
your Android SDK (Android Studio writes it for you).

### Release APK

`./gradlew :app:assembleRelease` writes a minified, signed APK to
`app/build/outputs/apk/release/app-release.apk`. Signing reads
`android/keystore.properties` (git-ignored):

```
storeFile=keystore/neuraldeck-release.jks
storePassword=…
keyAlias=neuraldeck
keyPassword=…
```

Create the keystore once with `keytool -genkeypair -keystore
keystore/neuraldeck-release.jks -alias neuraldeck -keyalg RSA -keysize 2048
-validity 10000` and keep it: Android only installs an update over an
existing install when both are signed with the same key. Without
`keystore.properties` the release build falls back to the debug key.

To install on a phone over wireless debugging (Developer options → Wireless
debugging, then pair once with `adb pair`), run `adb devices` to find its
serial and `adb -s <serial> install -r app/build/outputs/apk/release/app-release.apk`.

The default server is `http://halo.lan:8080`; change it under Settings →
Server. The address is the proxy (or any llama-server) root, without `/v1`.
Plain HTTP is allowed by the app's network security config because local
inference servers are usually not behind TLS.

## Layout

```
app/src/main/java/com/neuraldeck/chat/
  MainActivity.kt          edge-to-edge host, share-intent handling
  NeuralDeckApp.kt         Application: database, settings, API singletons
  data/Settings.kt         every setting, persisted as JSON in DataStore
  data/ChatRequest.kt      builds /v1/chat/completions bodies like the web UI
  data/ChatSync.kt         conversations mirrored with the deck account
  data/ImageCommand.kt     the /image command parser
  data/db/                 Room entities and DAOs (conversations, messages)
  net/LlamaApi.kt          OkHttp client: models, props, SSE streaming
  net/DeckApi.kt           the dashboard: sign-in, tools, image progress, chats, files
  net/ModelInfo.kt         model metadata, capability detection from the chat template
  ui/ChatViewModel.kt      state: conversations, streaming, attachments, settings
  ui/ChatScreen.kt         drawer + top bar + message list + composer + the empty-chat greeting
  ui/Lumen.kt              the spark, the gradient text and the account circle
  ui/MessageItem.kt        user and assistant bubbles, thinking block, actions
  ui/Composer.kt           input bar with attachment menu and send/stop
  ui/Drawer.kt             conversation list
  ui/ModelPicker.kt        "Model" label in the top bar, model sheet with badges and effort chips
  ui/SettingsScreen.kt     settings
  ui/ToolsSettings.kt      the Tools section: policies, MCP servers, memories
  ui/Markdown.kt           Markwon-backed Markdown renderer, deck images and file links
  ui/Media.kt              generated images, file chips, audio clips, the image-generation preview
  ui/ToolHelpDialog.kt     the tool help panel
  util/Images.kt           photo import, downscale, base64 data URLs
  util/Downloads.kt        saving generated files to Downloads and opening them
  tools/Tool.kt            the Tool base class, schema helpers, ToolContext
  tools/ToolRegistry.kt    deck pack + built-ins + llama-server + MCP, policies, the active set
  tools/DeckTools.kt       the deck's tools, run through /api/tools/run
  tools/WebTools.kt        web_search, fetch_url
  tools/UtilityTools.kt    date/time, calculator, weather
  tools/JsSandbox.kt       run_javascript in a network-less WebView
  tools/DeviceTools.kt     device status, location, intents, alarms, reminders, clipboard
  tools/PimTools.kt        calendar and contacts
  tools/MemoryTools.kt     remember/forget/list, search_conversations
  tools/Mcp.kt             MCP Streamable HTTP client
  tools/LlamaServerTools.kt  llama-server's /tools
```

## Not ported yet

PDF/audio/video attachments, voice input, conversation branching, and
import/export of the web UI's conversation files (chats synced through the
deck cover the common case).
