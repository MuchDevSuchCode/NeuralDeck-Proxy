# NeuralDeck-Proxy

A local LLM control room for [llama.cpp](https://github.com/ggml-org/llama.cpp),
[vLLM](https://github.com/vllm-project/vllm) and
[Crucible](https://github.com/jaedync/crucible-strix-halo), in one Python
package that runs on **Linux and Windows** (macOS for everything but GPU
telemetry). Ubuntu has [an installer of its own](#ubuntu) that sets it up
as a service.

* **Dashboard**: live CPU/GPU/VRAM/thermal telemetry, every running
  model server with the flags it was launched with, KV-cache occupancy, a
  roofline estimate, per-service start/stop, logs, and model management:
  launch, relaunch, delete, and download from Hugging Face.
* **Lumen**: the chat tab, the llama.cpp web UI's feature set in the look
  of the Lumen Android app (see below): Gemini-style tonal greys with blue
  as the one accent, the spark gradient, a drawer with a search pill,
  date-grouped chats (pin, rename, export/import) and a collapsible rail,
  the user's words in a bubble and every reply under the spark, a
  gradient greeting with suggestion pills, a rounded composer card with
  Tools and Image chips, and a full-screen viewer for pictures and
  videos (click one in the conversation). Underneath: a
  model picker with capability icons (vision, audio, video, reasoning,
  tools, speculative decoding), streaming markdown with code, tables and
  math, reasoning effort, edit/regenerate/continue/stop, image, PDF, text,
  audio, video and voice attachments, all sampling and penalty parameters,
  and tool calling with permission prompts: the deck's own weather, web
  search, page-fetch and clock tools, llama-server built-ins, a sandboxed
  JavaScript tool and MCP servers (relayed through the deck to avoid
  CORS), with a platform-wide switch and a per-chat switch. **About me**
  (Lumen Settings → About me), as on the phone: a preferred name,
  pronouns, birthday, occupation, home address (filled from the browser's
  location on request) and anything else, all optional; whatever is filled
  in joins the system message so the model can use it, and the name is the
  greeting on a new chat. It is kept on the deck with the account, as
  are all Lumen settings, so no account sees another's and nothing
  personal stays in the browser; a new account starts with its sign-in
  name as the preferred name and nothing else.
* **Prompt Lab**: send a prompt to any loaded model and watch it stream,
  with time-to-first-token, prefill/decode throughput and draft acceptance
  measured per run.
* **Benchmarks**: every request through the stack is recorded, from the
  Prompt Lab, from a standard prompt, or from any other client on your
  network. Compare models, backends, speculation settings and power modes
  on medians, or against a baseline row you choose.
* **Images and music**: an image tab over stable-diffusion.cpp, and a
  Music tab that writes and renders songs, matches a reference song and
  scores the likeness.
* **Abliteration**: a tab that runs Heretic on a model's safetensors
  weights to remove refusals, shows the trials as they finish, and saves
  the one you choose as a new model.
* **Settings**: point NeuralDeck at your model folders and server builds
  from the page itself, with a file picker, validation, and an honest
  account of which changes apply at once and which need a restart.
* **Cloud models, per account**: save your own OpenAI, Claude and Gemini
  API keys and their models join your model picker and your proxy token,
  for you alone. A `claude_code` chat tool asks Claude through Claude
  Code on your own plan.
* **Multimodal proxy**: one OpenAI- and Anthropic-compatible endpoint in
  front of every model you have running. It routes by model name,
  transcribes audio through whisper.cpp, turns video into frames for vision
  models, and relays speech synthesis. It also:
  * speaks **Ollama's API** and is an **MCP server**, for clients and
    agents that want those instead;
  * gives models stable names (**aliases** with standby models),
    picks a model from the request (**routers**), and can **load a model
    when a request names it**, stopping the least recently used one to
    make room;
  * routes to **other OpenAI-compatible servers** on your network as if
    their models were local;
  * counts **tokens per caller and model**, on a Settings panel and as
    Prometheus metrics.
* **`neuraldeck launch`**: starts Claude Code or Codex against the proxy
  with the address, token and model already set.
* **Model upkeep**: download from Hugging Face in the dashboard, and
  check what you downloaded for newer files there.
* **Fans and power mode**, on mini PCs with the Sixunited AXB35-02 board.

> **Sign-in is on by default.** The first start creates an `admin` account
> and prints its password to the log (and to a file in the data directory);
> you choose your own at first sign-in. The proxy is open until you generate
> a token for it under **Settings → Proxy Auth Tokens** (see
> [Security](#security)).

---

## Contents

* [Quick start](#quick-start)
* [How it fits together](#how-it-fits-together)
* [Requirements](#requirements)
* [Install](#install)
* [Backends: llama.cpp, vLLM and Crucible](#backends-llamacpp-vllm-and-crucible)
* [The dashboard](#the-dashboard)
* [Getting models](#getting-models)
* [Choosing a quantisation](#choosing-a-quantisation)
* [Image generation](#image-generation)
* [Prompt Lab](#prompt-lab)
* [Benchmarks](#benchmarks)
* [Music](#music)
* [Abliteration](#abliteration)
* [Android app](#android-app)
* [Using the proxy](#using-the-proxy)
* [How-to recipes](#how-to-recipes)
* [Settings reference](#settings-reference)
* [Configuring without the page](#configuring-without-the-page)
* [Command line](#command-line)
* [Where things are stored](#where-things-are-stored)
* [Dashboard API](#dashboard-api)
* [Troubleshooting](#troubleshooting)
* [Security](#security)
* [Uninstall](#uninstall)
* [Notes on portability](#notes-on-portability)
* [Documentation site](#documentation-site)

---

## Quick start

```bash
git clone https://github.com/MuchDevSuchCode/NeuralDeck-Proxy.git
cd NeuralDeck-Proxy
./install.sh                     # Windows: powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer builds a virtual environment, installs NeuralDeck, prints
what it found on your machine and opens the dashboard at
**http://localhost:8770**. Then:

1. **Settings → llama-server builds**: add the path to your `llama-server`
   binary if it wasn't found automatically.
2. **Settings → Model directories**: add the folders that hold your models.
3. **Dashboard → Models**: press **Launch** next to a model.
4. Point any OpenAI-compatible client at **`http://localhost:8080/v1`**,
   with `model` set to the name shown in the Models panel.

Afterwards, start it again any time with `neuraldeck up --open`.

On **Ubuntu**, `./install-ubuntu.sh` does the same and also installs the
system packages and sets NeuralDeck up as a service that starts at boot
(see [Ubuntu](#ubuntu)).

## How it fits together

```
     your apps / Claude Code / the dashboard's Prompt Lab
                          │
                    :8080 │  multimodal proxy      ← the port clients use
                          │  (routes by model name)
        ┌─────────────────┼──────────────────┬─────────────────┐
        │                 │                  │                 │
  :8081 llama-server  :8082 llama-server  :8083 vllm serve  :8090 whisper-server
        │                 │                  │
        └──────── :8770 NeuralDeck dashboard ┘   ← watches, launches, benchmarks
```

* The **proxy** owns the port your clients point at. It finds every model
  server in the llama port range (`8081-8089` by default) and routes each
  request by its `model` field.
* **Model servers** (`llama-server` or `vllm serve`) are launched by the
  dashboard into that port range. They keep running if the dashboard
  restarts.
* The **dashboard** is a separate port that observes the whole stack,
  launches and stops models, and records benchmarks.
* **Remote servers** you add (another NeuralDeck, or anything
  OpenAI-compatible) are routed to by the same proxy; their models show
  up beside the local ones.

## Requirements

* **Python 3.10+**.
* **A model server**, at least one of:
  * a built `llama-server` from [llama.cpp](https://github.com/ggml-org/llama.cpp),
    or a fork of it. Any recent build works: the launcher reads each
    binary's `--help` and only passes flags that build supports;
  * a [vLLM](https://github.com/vllm-project/vllm) install, in its own
    environment, to serve Hugging Face safetensors models (see
    [vLLM](#vllm)).
* **Optional extras:**
  * `whisper-server` from [whisper.cpp](https://github.com/ggml-org/whisper.cpp)
    for speech input;
  * `ffmpeg` for video input;
  * `huggingface_hub` for the in-dashboard model downloader (installed by
    the installer);
  * an OpenAI-compatible TTS server for speech output, or just Docker: the
    Servers panel then starts [Kokoro](https://github.com/remsky/Kokoro-FastAPI)
    for you, a small speech model whose voices read like a person;
  * ComfyUI, if you want to start and stop it from the dashboard.
* **GPU telemetry** comes from `nvidia-smi` (NVIDIA), `amd-smi` /
  `rocm-smi` / amdgpu sysfs (AMD), or Windows CIM. Without any of them the
  dashboard still works; the GPU panels just hide what nobody can report.

## Install

### With the installer (recommended)

**Linux / macOS**

```bash
git clone https://github.com/MuchDevSuchCode/NeuralDeck-Proxy.git
cd NeuralDeck-Proxy
./install.sh
```

**Windows** (PowerShell, in the cloned folder)

```powershell
powershell -ExecutionPolicy Bypass -File .\install.ps1
```

The installer:

1. finds a suitable Python 3.10+;
2. builds a virtual environment (default: `./venv`) and installs
   NeuralDeck into it, with the Hugging Face extras;
3. adds a launcher: `~/.local/bin/neuraldeck` on Linux/macOS, a Start Menu
   shortcut on Windows;
4. runs `neuraldeck doctor` to show what it found;
5. starts NeuralDeck and opens the dashboard.

Re-running it is safe. A virtual environment left half-built by an
interrupted run is detected and rebuilt.

| Installer flag | Effect |
| --- | --- |
| `--no-launch` / `-NoLaunch` | install only, don't start it |
| `--no-link` / `-NoShortcut` | skip the `~/.local/bin` launcher / Start Menu shortcut |
| `--dir <path>` / `-Dir <path>` | put the virtual environment somewhere else (relative paths are resolved) |

Nothing is installed system-wide: everything lives in the virtual
environment, plus a config file, logs and benchmark history in your user
data directory.

### Ubuntu

`install-ubuntu.sh` is the whole setup for Ubuntu 22.04 and newer (Debian
works the same). From a checkout:

```bash
git clone https://github.com/MuchDevSuchCode/NeuralDeck-Proxy.git
cd NeuralDeck-Proxy
./install-ubuntu.sh
```

Or on a machine with nothing on it yet, which fetches the code into
`~/NeuralDeck-Proxy` first:

```bash
curl -fsSL https://raw.githubusercontent.com/MuchDevSuchCode/NeuralDeck-Proxy/main/install-ubuntu.sh | bash
```

Run it as yourself, not with `sudo`. It:

1. installs the system packages that are missing (`python3-venv`,
   `python3-pip`, `git`, `curl`, `ffmpeg`), showing you the `sudo apt-get`
   command and asking first. This is the only step that needs root;
2. builds the virtual environment in the checkout and installs NeuralDeck
   into it, with the Hugging Face extras;
3. adds the `neuraldeck` command to `~/.local/bin`;
4. sets up two services of your own user, `neuraldeck` (the dashboard) and
   `neuraldeck-proxy`, starts them, and turns on lingering so they start
   at boot before you sign in. Model servers the dashboard launched keep
   running when it restarts;
5. runs `neuraldeck doctor`, and prints the dashboard's address and where
   the first admin password is.

| Option | Effect |
| --- | --- |
| `--no-apt` | install no system packages; say which are missing and stop |
| `--no-service` | no services; start it yourself with `neuraldeck up` |
| `--no-boot` | services that start when you sign in, not at boot |
| `--no-link` | do not add `~/.local/bin/neuraldeck` |
| `--dir <path>` | where to fetch the code to (default `~/NeuralDeck-Proxy`) |
| `--update` | fetch the newest code, reinstall, restart both services |
| `--print-units` | print the two service files and change nothing |
| `--uninstall` | remove the services, the command and the virtual environment; keeps your settings, chats and models |
| `--uninstall --purge` | also delete the data directory, after asking |
| `-y`, `--yes` | do not ask before `sudo` or before deleting |

Running it again is safe. Day to day:

```bash
systemctl --user restart neuraldeck neuraldeck-proxy   # after changing code
journalctl --user -u neuraldeck -f                     # the dashboard's log
systemctl --user stop neuraldeck neuraldeck-proxy      # stop both
```

Settings given as `NEURALDECK_…` environment variables when the installer
runs are written into the services, so `NEURALDECK_DECK_PORT=9000
./install-ubuntu.sh` keeps that port. Where there is no systemd session
for your user (a container), it installs everything else and tells you to
start it with `neuraldeck up`.

GPU drivers, llama.cpp and Docker are not installed for you: build or
install `llama-server` as its project describes, then add its path under
**Settings → llama-server builds**.

### Version

The version is the time of the newest change in the code, written like
`20261217-160205` (year, month, day, then hour, minute, second), so a
later version is always a larger number. It is read from the checkout's
git history when NeuralDeck starts; nothing has to be raised by hand.

* **Settings** shows it at the top, with a note when a newer version has
  been fetched but the dashboard or the proxy is still running the old
  one and needs a restart.
* `neuraldeck --version` and the first line of `neuraldeck doctor` print
  it, and the proxy's `/health` carries it as `version`.
* A copy without its git history (a zip download) uses the time its
  newest source file was written instead.

### Manually, or into an existing environment

```bash
pip install -e ".[hub]"     # or: pip install -r requirements.txt
neuraldeck doctor           # what this machine looks like to NeuralDeck
neuraldeck up --open        # start the proxy and the dashboard
```

From a checkout, without installing anything, the wrapper scripts build a
virtual environment on first run:

```bash
./scripts/neuraldeck.sh            # Linux / macOS
.\scripts\neuraldeck.ps1           # Windows PowerShell
```

### Updating

```bash
cd NeuralDeck-Proxy
git pull
```

On Ubuntu with the services, `./install-ubuntu.sh --update` does all of
it: fetches the code, reinstalls and restarts both services.

Otherwise restart by hand: press **Ctrl+C** in the terminal running NeuralDeck and start
it again, and restart the proxy from the **Servers** panel (**Stop**, then
**Start**). The proxy runs as its own process and survives dashboard
restarts, so it keeps the old code until you restart it. Model servers
keep running throughout.

## Backends: llama.cpp, vLLM and Crucible

A **backend** is a labeled path to a model server executable, set in
**Settings → llama-server builds**. The launch form picks one per launch,
so you can keep several and switch between them.

### llama.cpp builds

Add a label and the path to a `llama-server` binary. Examples of why you
might keep more than one:

| Label (example) | Why |
| --- | --- |
| `llama.cpp` | upstream, for most GGUF models |
| a fork with speculative-decoding extras | MTP heads (e.g. Gemma 4 assistant heads, Qwen NextN) and extra KV-cache types that upstream lacks |
| a fork for a special quant format | some formats (for example ternary `PTQ1_0`/`PQ2_0` models) only load on the fork that introduced them |
| `rdna` | [llama-cpp-rdna-boosts](https://github.com/stew675/llama-cpp-rdna-boosts) (upstream plus RDNA3/3.5/4 patches): on a Strix Halo it reads prompts ~20% faster on Qwen3.5-architecture models (Ornith, Qwen3.8) and runs their DFlash drafts ~15% faster |

A shallow clone reports a build number of 1 (the commit count), which
throws off "newest build" choices; build with
`-DLLAMA_BUILD_NUMBER=<n>`, the number of the upstream `b<n>` tag the
tree is at.

The launcher reads each binary's `--help` once and only passes flags that
build accepts, so upstream and forks both work without configuration. The
A/B workflow is simple: launch the same model on two backends and compare
them on the Benchmarks tab.

If NeuralDeck can't find a `llama-server` at all, it looks on `PATH`, then
in `~/llama.cpp/build/bin/` (and the usual Windows build folders). Add the
path in Settings if yours lives elsewhere.

### vLLM

vLLM serves Hugging Face **safetensors** models (including AWQ, GPTQ, FP8,
compressed-tensors, and EXL3 via a plugin). NeuralDeck treats any backend
whose executable is named `vllm` as a vLLM backend.

**1. Install vLLM in its own environment.** vLLM pins its own PyTorch and
CUDA build, so keep it out of NeuralDeck's environment. With conda
(using conda-forge avoids Anaconda's channel terms prompt):

```bash
conda create -y -p ~/vllm-env --override-channels -c conda-forge python=3.12 pip
~/vllm-env/bin/python -m pip install -U vllm huggingface_hub
~/vllm-env/bin/python -c "import vllm, torch; print(vllm.__version__, torch.version.cuda, torch.cuda.is_available())"
```

A plain `python3 -m venv ~/vllm-env` works just as well if your system
Python is a version vLLM supports.

**2. Register it.** In **Settings → llama-server builds**, add a label
(e.g. `vLLM`) with the path `~/vllm-env/bin/vllm`. `neuraldeck doctor`
runs `vllm --version` to confirm it works.

**3. Launch a safetensors model.** Folders holding `config.json` and
`*.safetensors` appear in the Models panel with a **safetensors** badge.
Press **Launch** and the form switches to your vLLM backend automatically.
The first start takes a few minutes (vLLM compiles kernels and captures
CUDA graphs); later starts are faster.

What NeuralDeck does for a vLLM launch:

* **Flags come from vLLM's own help** (`vllm serve --help=all`, read once
  and cached): `--served-model-name`, `--max-model-len` (your context),
  `--max-num-seqs` (your slots), `--gpu-memory-utilization`,
  `--enable-prefix-caching`.
* **Model-specific options are detected:** reasoning and tool-call parsers
  for Qwen-family models (`qwen3_xml` when the chat template writes
  `<function=…>` calls, otherwise `hermes`) and for Gemma 4 (`gemma4`),
  the model's own MTP layers as `--speculative-config` when speculation is
  `auto` — or a separate MTP head shipped as a subfolder of the model
  (e.g. `mtp/` holding Gemma 4's assistant model), drafting 4 tokens — and
  `enable_thinking: false` as the default template argument when thinking
  is off. If a launch fails with speculation on, it's retried without it.
* **VRAM is sized to what's free**, so vLLM can run beside llama-servers.
  `--gpu-memory-utilization` is set to the free share of the card less a
  512 MiB margin, capped by `vllm_gpu_frac_max`. A model that plainly
  can't fit is refused before anything starts, with a message saying how
  much it needs and how much is free.
* **The environment is prepared:** the vLLM environment's `bin` goes first
  on `PATH`, `CUDA_HOME` points at the CUDA toolkit pip installed into it
  (flashinfer compiles kernels with it), and
  `VLLM_USE_FLASHINFER_SAMPLER=0` is set unless you set it yourself.
* **Readiness** is `/health` plus the served name in `/v1/models`, with up
  to 20 minutes allowed for the first start.

Things that differ from llama.cpp:

* **Context is per request.** vLLM's `--max-model-len` applies to each
  request; it isn't split across slots the way llama.cpp splits `ctx`.
* **vLLM reserves memory up front.** It claims its whole
  `--gpu-memory-utilization` share at start-up for its KV cache, so the
  memory pressure panel reads *tight* while it runs. That's expected, and
  it doesn't grow further.
* **Background traffic isn't benchmarked.** vLLM logs no per-request
  timings, so its runs are recorded from the Prompt Lab and the standard
  bench only.

#### EXL3 models on vLLM

EXL3 (ExLlamaV3) checkpoints, such as `orcarouter/OrcaSAQ-2-27B`, need
`quant_method: exl3` support, which stock vLLM doesn't have. The model's
publisher supplies a vLLM plugin; it also needs the `exllamav3` CUDA
extension, which isn't on PyPI and must match your PyTorch and CUDA
versions exactly:

```bash
PY=~/vllm-env/bin/python
$PY -c "import torch; print(torch.__version__, torch.version.cuda)"   # e.g. 2.13.0 13.0
# pick the matching wheel from https://github.com/turboderp-org/exllamav3/releases
#   (cu128.* for CUDA 12.x, cu132.* for CUDA 13.x; torchX.Y.0; cp312 for Python 3.12)
$PY -m pip install --no-deps ./exllamav3-<version>+cu132.torch2.13.0-cp312-cp312-linux_x86_64.whl
$PY -m pip install marisa_trie
# flashinfer's JIT needs nvcc at PyTorch's CUDA minor version, not the newest
$PY -m pip install "nvidia-cuda-nvcc==13.0.*"
# then the model's plugin, per its README (pin a commit you've reviewed)
```

Plugins from model publishers are third-party code that runs inside the
server process. Read one before installing it, and pin the commit you read
rather than tracking a branch.

### Crucible

[Crucible](https://github.com/jaedync/crucible-strix-halo) is an inference
engine written for AMD Strix Halo (gfx1151). It serves **EXL3 and FP8
safetensors** checkpoints of the models it has an engine for, which is
Qwen4-35B-A3B in its current release. On this hardware it runs Qwen4 about
twice as fast as llama.cpp for coding (`bench/code_bench.py`, same tasks,
both timed from the client):

| | llama.cpp (Q6_K, MTP + n-gram) | Crucible (EXL3 5.05 bpw) |
|---|---|---|
| Six-task session | 248 s | 137 s |
| Prompt reading | ~500 tok/s | ~1,850 tok/s |
| First token, 20k-token prompt | 41 s | 11 s |
| Writing code | 57 tok/s | 97 tok/s |

**1. Build it.** Clone a release tag, build the Qwen4 engine, and give the
checkout a venv with its server's few dependencies:

```bash
git clone --depth 1 --branch v0.42.13 https://github.com/jaedync/crucible-strix-halo.git
cd crucible-strix-halo
make qwen4-engine                        # ~20 min; ROCm 7.2 is enough
python3.12 -m venv .venv && .venv/bin/pip install numpy Jinja2 tokenizers Pillow
```

**2. Download a checkpoint** into a model directory, for example
`hf download ProCreations/Qwen4-35B-A3B-EXL3-5.05bpw --local-dir
~/models/Qwen4-35B-A3B-EXL3-5.05bpw` (44 GB: 20 GB of it is the n-gram
embedding table, which stays in host memory).

**3. Add the backend** in Settings, with the path to the checkout's
`crucible` script (e.g. `~/crucible-strix-halo/crucible`). A backend whose
executable is named `crucible` is a Crucible backend; `neuraldeck doctor`
checks that its engine is built.

What NeuralDeck does for a Crucible launch:

* **Only what it can run is offered.** The launch form offers a Crucible
  backend for EXL3/FP8 folders of a family it has a built engine for, and
  recommends it there. vLLM is never offered for EXL3 or EXL2 weights.
* **The server is the checkout's own**: `python -m server <folder>` run
  from the checkout, with `CRUCIBLE_PLE_HOST=1`, `--no-update-check`, the
  deck's model name as the served id (`--model-id`), and `--vision` for
  models with a vision tower. Slots become `--streams` (at most 8);
  thinking off becomes `--default-thinking off`.
* **It listens on 127.0.0.1 only.** Clients reach it through the proxy.
* **Context is per stream.** `--ctx` applies to each stream, as vLLM's
  context applies to each request.
* **The proxy adapts requests to it.** Crucible's Anthropic Messages API
  refuses fields newer than it knows. Claude Code sends several of them
  (`context_management`, adaptive thinking, extra keys on tool
  definitions), so the proxy removes or rewrites those, and drops
  llama.cpp-only fields such as `cache_prompt` from chat requests.
  `/v1/models` reports its window as `meta.n_ctx`, like llama-server.
* **Speculation is always on.** Crucible always drafts with the model's
  MTP head, plus prompt lookup; speculation **off** turns lookup off.

## The dashboard

The dashboard is at `http://localhost:8770`. It has six views: Dashboard,
Chat, Prompt Lab, Benchmarks, Music and Settings.

On a phone, install it as an app: the page carries a web app manifest, so
Chrome, Edge and Samsung Internet on Android show an install button (a phone
with a plus) in the top bar that puts a NeuralDeck icon on the home screen;
the icon opens the deck full screen, with no browser around it. On an iPhone
the same button explains the Safari way (Share → Add to Home Screen). A
browser that can do neither gets a full-screen toggle instead. The manifest,
icons and a small service worker (it caches nothing; it only makes the deck
count as an app) are served without sign-in at `/static/` and `/sw.js`;
everything else still needs an account. Installing needs HTTPS, so on a
phone use the ngrok URL below, whose rule passes those paths to the deck.

### Signing in and accounts

The dashboard asks for an account. On the very first start, with no
accounts yet, NeuralDeck creates **`admin`** with a random password and
prints it in its log; the sign-in page points at the file it was also
written to, `admin-initial-password.txt` in the data directory. At the
first sign-in you choose your own password, and the file is deleted.

Click your name in the header for the account menu: **Account · Change
Password**, **Manage Users** (admins) and **Sign Out**. Each account in
Manage Users has a set of checkboxes, one per view, and an **Admin** box:

* **Dashboard**: telemetry, the model list, launching and stopping
  models, the Servers panel and its logs, deleting models, the Hugging
  Face downloader.
* **Chat**: the Lumen tab, including its tools and MCP relay.
* **Prompt Lab**: sending prompts and recording their timings.
* **Benchmarks**: reading, deleting and clearing the benchmark history.
* **Abliteration**: starting, stopping and deleting Heretic jobs and
  saving the models they make.
* **Settings**: reading and saving settings, the folder picker, and
  restarting NeuralDeck.
* **Admin**: everything above, plus this Users panel and the proxy auth
  tokens.

A user sees only the tabs they have, and the API calls behind a view they
lack are refused with *no access to …*. Ticking a box applies at once.
New accounts start with every view but Settings.

* **Add User** takes a name, a temporary password and the access boxes.
  The new user chooses their own password at first sign-in.
* **Reset Password** sets a temporary one the same way and signs that
  user out everywhere.
* **Status** shows who is using the deck: **Online** while an account has
  the dashboard open or made a request in the last 45 seconds, otherwise
  when it was last seen. The list refreshes itself every 15 seconds while
  the panel is open.
* **Delete** removes the account and ends its sessions. Its chats,
  settings, files, notes, memories, browser profile and scheduled tasks are moved to `removed/` in the data
  directory (yours to keep or delete), so a later account of the same name
  starts empty, with its own music library. You cannot delete
  yourself, untick your own Admin box, or delete the last admin.
* Everyone changes their own password under **Account** in that menu.

Chats are per account. Each signed-in user has their own conversation
history, kept on the deck under `chats/<name>/` in the data directory, so
nobody sees anyone else's chats and a history follows its account to any
browser. Chats that an older NeuralDeck kept in the browser are moved to
the account of whoever opens the Chat tab in that browser next, then
cleared from it. With sign-in off there is one shared history.

Sessions last 30 days of inactivity and survive a restart. Ten failed
sign-ins in ten minutes lock that name for a few minutes. Passwords are
stored as scrypt hashes in `users.json`, sessions in `sessions.json`,
both readable only by your user.

To run without sign-in, turn off **Dashboard Sign-In** under **Settings →
Ports** (or set `deck_auth` to `false`); anyone who can reach the port is
then an admin. Locked out? Delete `users.json` from the data directory and
restart: a fresh `admin` with a new printed password is created.

### Dashboard panels

| Panel | Shows |
| --- | --- |
| **CPU** | model, frequency, temperature, core/thread count, load |
| **Per-core utilization** | load per logical core |
| **GPU / Accelerator** | device, temperature, clocks, power, fan, utilization, VRAM (plus the shared GTT pool on AMD APUs) |
| **Memory pressure** | a verdict (ok / watch / tight) from RAM, VRAM and swap, with advice |
| **Roofline / Bottleneck** | an estimated decode ceiling from memory bandwidth ÷ weight bytes, and how close the live decode speed gets to it |
| **Storage** | usage of each model folder's disk, and disk read/write |
| **Network / Processes** | network rates, thread count, busiest processes |
| **History** | charts of CPU/GPU %, prefill/decode throughput, VRAM, GPU temperature and KV-cache fill per instance |
| **Models** | every discovered model, with launch controls (below) |
| **Servers** | every running model server and service, with Stop/Start |
| **Multimodal stack** | whisper model and transcriptions, proxy requests and errors |
| **Inference** | live stats for a running instance: health, requests, prefill/decode t/s, context use |
| **Logs** | tabs for the newest model log, the proxy, whisper and the launch log |

Panels can be **dragged to reorder** by their heading (a ⠿ grip appears on
hover or keyboard focus; ↑/↓ move a focused panel). **Reset layout** in
the header restores the default arrangement.

**Themes:** the header's theme picker offers **NeuralDeck** (the default
dark violet look), **Dark**, **Light**, **System** (Dark or Light, following
the device), and **llama.cpp**: the llama.cpp web UI's own look, as
**llama.cpp Light**, **llama.cpp Dark**, or **llama.cpp System** to follow the
device. The choice is remembered per browser. The Lumen tab keeps the
Android app's palette whichever theme is picked, dark or light to match it.

### Launching a model

The Models panel lists every model found in your model directories. Icons
show what each can do:

| Icon / badge | Meaning |
| --- | --- |
| 👁 | vision (an mmproj projector is paired) |
| 🎬 | video, as frames through the proxy |
| ⚡ | a draft head for speculative decoding: MTP/NextN, or a DFlash, EAGLE-3 or DSpark draft model |
| 💭 | a chat template that supports thinking |
| 🧬 | an embedding model |
| **safetensors** | a Hugging Face format model that needs a vLLM backend |

**Launch** (or **Relaunch**) opens a dialog with the launch settings,
already filled in for the model: the ones it last launched with, or, with
none saved, the **recommended** ones for best performance, each with its
reason listed under the controls. Each model row shows which it will get:
⚙ saved, ✦ recommended. The recommendations:

* **backend**: one that can load the model at all (its architecture and
  its pre-tokenizer, `tokenizer.ggml.pre`, are in the build's `libllama`,
  and a fork-only tensor type such as Bonsai's
  `PTQ1_0`/`PQ2_0` is in its `libggml`); builds that can't are shown but
  can't be picked. Qwen3.5-architecture models (Ornith, Qwen3.8) get a
  backend labeled `rdna` when there is one (it reads their prompts ~20%
  faster, measured). Muse Glimmer, Inkling 2, Nemotron-H and Ornith
  otherwise get the newest build (highest `--version` build number): it
  runs Muse's DFlash draft, only recent builds know Inkling 2's looped
  architecture, older builds fail on Nemotron 3.5, and it reads Ornith's
  prompts faster than atomic. Everything else gets the default backend.
* **context**: the deck default, or 131,072 for a coding model (`code`,
  `coder`, Devstral, Codestral, Ornith…), never above what the model was
  trained for. The dialog's **max** button sets the context to the model's
  trained maximum for every slot (the total is split across slots, up to
  1,048,576), and a launch over that per slot is refused before it starts.
* **spec**: `auto` when the model has a draft head; `ngram` for a coding
  model without one. A block draft (DFlash, DSpark) drafts 16 tokens, its
  trained size, except Inkling 2's, which drafts 4: it accepts short
  drafts far better (code 28 → 39 tok/s; 8 or 16 are slower). Qwen4's MTP
  head drafts 2 tokens instead of the build's 3, with n-gram drafts from
  the prompt beside it (`--spec-type draft-mtp,ngram-mod`): on the code
  benchmark it writes 48 → 57 tok/s, and returns an edited file at 139
  tok/s instead of 56.
* **sampling**: the publisher's settings from the GGUF header
  (`general.sampling.*`: temp, top-k, top-p, min-p, repeat penalty), or a
  known family's (gpt-oss, Mistral Nemo, Qwen3-VL Instruct). They replace
  the deck-wide sampling settings key by key, and the launch log says so.

Once a launch is up, its settings are saved for that model
(`model_prefs.json` in the data directory) and are what the dialog opens
with next time; **Use recommended** in the dialog goes back to the
recommendations, and **forget** on the row drops the saved ones (deleting
the model does too). A launch through the API or the agent's
`launch_model` tool that leaves a setting out takes the saved one, then
the recommended one.

The launch settings:

| Control | Meaning |
| --- | --- |
| **backend** | which server build to use (vLLM backends are labeled). A llama.cpp build that doesn't know the model's architecture or pre-tokenizer (the name isn't in the build's `libllama`; Qwen4's `qwen4exp` architecture arrived before its `qwen4` tokenizer) is swapped for one that does before launching, preferring one that can also run the model's draft head, and the launch log says so |
| **slots** | parallel requests. llama.cpp splits the context across them; vLLM uses it as `--max-num-seqs` |
| **ctx** | context size in tokens. The note beside it shows the per-request budget |
| **spec** | `auto` uses the model's draft head when it has one (MTP, or a DFlash/EAGLE-3/DSpark draft as `--spec-type draft-dflash` etc.); `ngram` drafts from the context and needs no draft model; `off` disables speculation (useful for A/B timing) |
| **thinking** | reasoning budget for models that support it: `off`, `low` (1024 tokens), `medium` (4096), `high` (unlimited). On llama.cpp builds with `--reasoning`, `off` is `--reasoning off` alone. Models whose template takes a `reasoning_strength` (Muse Glimmer) or a `reasoning_effort` that goes down to `none` (Inkling 2) instead always reason; the level is passed as that variable, `off` as `none` (the shortest reasoning the model does) |
| **replace running instances** | stop what's running first, instead of launching alongside it |
| **search** | narrows the list: every word must match the name, folder or a feature (`vision`, `mtp`, `thinking`, `gguf`, `safetensors`, `running`). `/` focuses it, `Enter` launches when exactly one model matches, `Esc` clears it |

Buttons on each model row:

* **Launch** starts the model on the next free port in the llama port
  range. If the model's format doesn't suit the selected backend, the form
  switches to a compatible backend and says so.
* **Relaunch** (on a model that's already serving) stops that instance and
  starts it again on the same port with the current settings.
* **✕** deletes the model's files. For a GGUF model that's only its own
  files (its shards, mmproj and draft head); for a safetensors model it's
  the whole folder, since the folder is the model. It never touches
  anything outside your model directories, a symlinked folder loses only
  the link, and it's hidden while the model is serving.

Before launching alongside other models, NeuralDeck checks free VRAM and
refuses with an explanation if the model won't fit.

### Servers and logs

The **Servers** panel lists every running model server with its port,
backend, context, slots, KV cache, speed and pid, plus the proxy,
whisper-server and any optional services. **Stop** and **Start** act on
them directly. The **Logs** panel follows the newest model log without
jumping to the bottom while you scroll up to read, or while you select
text.

## Getting models

### The Hugging Face downloader

Press **⬇ Get models** in the Models panel.

* **Search** by name, or leave the box empty to browse. Sort by trending,
  downloads or likes.
* **Hover over a result** (or tab to it) to see a short description from
  its model card. For quantised repos, whose cards are mostly packaging
  notes, the base model's description is shown. Open a repo and the same
  description appears above its file list.
* **GGUF / vLLM toggle.** GGUF mode (the default) lists GGUF repos for
  llama.cpp. vLLM mode lists safetensors repos and downloads the whole
  repo; it's available once a vLLM backend is configured.
* Downloads **queue**, show progress next to the ⬇ Get models button even
  with the dialog closed, can be canceled, and refresh the model list when
  they finish.

**In GGUF mode, what to tick:**

| File | Do you need it? |
| --- | --- |
| **one quant** (e.g. `…-Q4_K_M.gguf`) | **Yes.** This is the model. See [Choosing a quantisation](#choosing-a-quantisation) |
| an **mmproj** (`mmproj-F16.gguf`) | Only for image input. It's the vision projector |
| an **MTP head** (`mtp-…gguf`, `…-assistant…`) | Optional, for faster decoding with speculation on a backend that supports it |
| a **DFlash / EAGLE-3 / DSpark draft** (`dflash-…gguf`, `eagle3-…`, `dspark-…`) | Optional, the same idea as an MTP head: a small model trained to draft for this one. Needs a build with the matching `draft-…` type (mainline does) |
| `BF16/…`, `F16` | Usually not. These are the full-precision originals |

The file list labels each helper file's role and marks the recommended
mmproj (F16 first) and MTP head (Q8_0 first; for a DFlash/EAGLE-3/DSpark
draft, Q4_K_M first, which drafts fastest) with ★. A folder holding several
such drafts launches with the smallest. **When you tick your
first quant, the recommended mmproj and MTP head are ticked too**, with a
note saying so. Untick either to skip it. Split models (`-00001-of-00003`)
tick and untick all their parts together.

Everything you tick lands in one folder named after the main weights, so
discovery pairs the model with its mmproj and head automatically. Files
from repo subfolders are moved up into that folder.

### Checking downloaded models for updates

**⟳ Check My Models for Updates** in the downloader compares every
model on this machine with its repository on Hugging Face and lists
which have newer files there. **Update** downloads just the changed
files again, over the old ones, into the folder the model is in. Stop
the model first if it is running.

The same check runs by itself once a day (and shortly after a start,
when the last one is more than a day old). When it finds newer files,
the dashboard shows a notice naming the models; **Show** opens the
list with its Update buttons. A notice is shown once per finding in
each browser and returns only when something else changes. **Check
Models for Updates Daily** in Settings → Models turns the daily check
off, leaving only the button. The last result is kept in
`model_updates.json`.

* A file counts as changed when the repository now holds different
  content under the same name. Model cards, licences and pictures are
  not counted.
* The downloader notes which repository each folder came from
  (`.neuraldeck-source.json` in the folder). For folders older than
  that, the repository is searched for by name and accepted only on
  proof: one of its files is byte-for-byte the one here, or the
  downloaded version is in its history. Without proof the model is
  listed as unknown, as is one that was copied in by hand.
* The check sends the names of your models to huggingface.co, which
  is why the daily one can be switched off. Your Hugging Face token is
  used if you saved one (for the daily check, an administrator's), so
  gated and private repositories are checked too.

### Adding models by hand

A model is a folder under a model directory:

```
~/models/
├── Qwen3-8B-Q4_K_M/                      ← GGUF model: folder name = model name
│   ├── Qwen3-8B-Q4_K_M.gguf
│   └── mmproj-F16.gguf                   ← optional: vision
├── gemma-4-26B-A4B-it-UD-Q4_K_XL/
│   ├── gemma-4-26B-A4B-it-UD-Q4_K_XL.gguf
│   ├── mmproj-F16.gguf
│   └── mtp-gemma-4-26B-A4B-it.gguf       ← optional: MTP draft head
├── Big-Model-Q4_K_M/
│   ├── Big-Model-Q4_K_M-00001-of-00002.gguf   ← split models: all parts together
│   └── Big-Model-Q4_K_M-00002-of-00002.gguf
└── OrcaSAQ-2-27B/                        ← safetensors model (vLLM)
    ├── config.json
    ├── model-00001-of-00004.safetensors …
    └── tokenizer.json …
```

A lone `.gguf` directly in a model directory is listed too, named after
the file.

NeuralDeck reads each GGUF's **header**, not its filename, to decide
whether it carries an MTP/NextN head and whether its chat template does
reasoning, because filenames lie about both. A file is treated as a draft
head if its name marks it as one (`mtp`, `nextn`, `assistant`, `draft` as
a separate word, `dflash`, `eagle3`, `dspark`) or its header says it's an
assistant model. A head whose header architecture is `dflash`, `eagle3` or
`dspark` is launched as that kind (`-md <file> --spec-type draft-dflash
--spec-draft-n-max 16`; llama.cpp clamps the length to the draft's trained
block size); any other head is an MTP head.

For a safetensors folder, the quantisation (`exl3 3.21bpw`, `gptq 4bit`,
`awq`, `fp8` …), architecture, vision support, MTP layers and reasoning
template come from `config.json`, `quantization_config.json` and the chat
template.

### mmproj files: which and when

* The **F16** mmproj is the right default. BF16 is the same size and fine
  on recent GPUs; F32 is twice the size for no visible gain.
* An mmproj is tied to its **base model**. It works with every quant of
  that model and usually with fine-tunes of the same base. It doesn't work
  with other sizes of the same family, or other families: llama.cpp
  refuses it with an embedding-size mismatch.
* To reuse one across several quants without copies, symlink it into each
  model's folder. NeuralDeck follows the link, and deleting the model
  removes only the link.

```bash
ln -s ~/models/gemma-4-26B-A4B-it-UD-Q4_K_XL/mmproj-F16.gguf ~/models/gemma-4-26B-A4B-it-UD-Q5_K_XL/
```

## Choosing a quantisation

| Format | What it is | Bits/weight | When to pick it |
| --- | --- | --- | --- |
| **Q4_K_M / Q5_K_M / Q6_K** (K-quants) | blocks of small integers with per-block scales; S/M/L/XL bump the sensitive tensors to more bits | ~4.8 / 5.7 / 6.6 | the safe default on any hardware |
| **IQ4_XS / IQ3_XXS / IQ2_M** (I-quants) | blocks coded against a lookup table; more quality per bit | ~4.25 / 3.1 / 2.7 | when memory is tight. Fast on GPU, slower on CPU |
| **UD-…** (Unsloth Dynamic) | per-layer precision chosen by calibration | varies | consistently good; a strong first choice when offered |
| **imatrix / i1** | calibration data guided which weights keep precision | – | prefer it at 4 bits and below |
| **MXFP4** | 4-bit floats with a shared power-of-two scale per 32 values | 4.25 | for models *released* in MXFP4 (e.g. gpt-oss), or on GPUs with FP4 hardware (NVIDIA Blackwell and newer). Elsewhere, K- or I-quants are usually better at the same size |
| **Q8_0** | plain 8-bit | 8.5 | near-lossless, if it fits |
| **BF16 / F16** | the original weights | 16 | reference quality; rarely practical |

A rule of thumb: pick the largest quant that leaves room for the context
you want. Weights plus KV cache must fit in VRAM; the KV cache grows with
context length and slots.

### Chat tools

A model with tool support (the wrench icon in the model picker) can call
tools from the Chat tab. The deck brings a pack of its own, run on the
deck so keys never reach the browser. A tool that is not set up, not
reachable, or beyond the account's access is simply not offered.

| Tool | Does | Needs |
| --- | --- | --- |
| `get_datetime` | the date and time, in a named zone or the deck's | nothing |
| `get_weather` | current conditions and a 1–7 day forecast for a place, from Open-Meteo; °F, mph and inches unless metric is asked for | nothing |
| `web_search` | titles, URLs and snippets for a query | a Brave Search API key or a SearXNG URL |
| `news` | recent news articles on a topic | the same |
| `fetch_url` | a page as readable text, so a search result can be read | nothing |
| `wikipedia` | an article summary, which beats a search snippet for facts | nothing |
| `calculate` | arithmetic and math functions, exactly | nothing |
| `unit_convert` | length, mass, temperature, volume, area, speed, time, data, energy, power, pressure | nothing |
| `currency` | exchange rates (ECB via frankfurter.app) | nothing |
| `run_python` | Python 3.12 with numpy, pandas, sympy, matplotlib and the account's installed packages in a throwaway container: no network, 2 CPUs, 1 GB, a timeout | Docker; the image builds itself on first use |
| `workspace_list`, `workspace_read`, `workspace_write`, `workspace_edit`, `workspace_delete`, `workspace_grep` | the account's code projects: folders that persist between chats, with files to read, write, edit by exact replacement, delete and search | nothing |
| `workspace_run` | a shell command in a project inside the sandbox (bash, Python, Node 24, git, ruff, black, prettier, shellcheck, sqlite3; no network; 2 GB; a timeout up to 10 min) | Docker |
| `workspace_export` | the project as a zip to download | nothing |
| `install_packages` | pip (wheels only, into the account's package folder) or npm (into a project, scripts disabled); the one sandbox step with network | Docker; Sandbox Package Installs on |
| `git` | clone, init, status, diff, log, add, commit, branch, checkout, fetch, pull, remote, a downloadable patch; push when allowed | Docker; push needs the GitHub token and Allow Git Push |
| `diff_text`, `apply_patch` | a unified diff of two texts or files; apply one to a project (checked first) | nothing / Docker |
| `lint_code`, `format_code` | ruff and shellcheck, a JavaScript syntax check, prettier; ruff or black and prettier formatting, inline or in place | Docker |
| `run_tests` | pytest or npm test (or a given command) with a pass/fail summary | Docker |
| `test_regex` | matches, groups, spans, a replacement and a split for a pattern against sample text | nothing |
| `package_info` | a package's latest version, date, summary, license, links and dependencies from PyPI, npm, crates.io or the Go module proxy | nothing |
| `python_help` | pydoc of a module, class or function available in the sandbox | Docker |
| `json_yaml` | validate (with line and column), format, minify, YAML both ways, an outline, JMESPath queries, JSON Schema validation | nothing |
| `run_sql`, `sql_import` | SQL on a per-account SQLite scratch database that persists; CSV import with inferred types | nothing |
| `browse` | a page in headless Chromium: text, links, form fields and a screenshot shown in the chat; steps to click, fill, press, select, scroll and run JavaScript | Docker; the browser image (about 2 GB) builds itself on first use |
| `read_github` | a repo's tree, a file, the README, an issue or a PR with comments | nothing (a token raises the rate limit) |
| `search_chats` | the account's own saved conversations | nothing |
| `list_documents`, `search_documents`, `read_document` | files in the account's document folder and a shared one: text, markdown, code, CSV, JSON, PDF | files in `documents/<account>/` or `documents/_shared/` in the data directory |
| `deck_status`, `list_models` | what is loaded, memory and GPU headroom, throughput; what could be launched | the Dashboard view |
| `launch_model`, `stop_model` | load or unload a model | the Dashboard view |
| `benchmark` | the standard bench on a loaded model, recorded in the Benchmarks tab | the Benchmarks view |
| `create_document` | a downloadable document rendered from Markdown: PDF, Word (.docx), HTML, Markdown or plain text, with headings, lists, tables and code blocks | the `markdown`, `fpdf2` and `python-docx` packages (installed with the deck) |
| `create_spreadsheet` | a downloadable Excel workbook, one or more sheets of rows, formulas included | the `openpyxl` package (installed with the deck) |
| `write_file` | any text file to download: CSV, JSON, YAML, code, SVG, config, notes | nothing |
| `generate_image` | an image from sd-server (or ComfyUI), shown inline in the reply; given a picture from the chat, a restyled or edited version of it | sd-server running (see [Image generation](#image-generation)), or ComfyUI plus a workflow file |
| `speak` | a speech clip from the TTS endpoint, playable in the reply | the TTS service running |
| `schedule_task`, `list_tasks`, `cancel_task` | prompts the deck runs on an interval or at a time of day, with these tools, each result saved as a new chat | nothing |
| `home_assistant` | list entities, read a state, call a service | a Home Assistant URL and token |
| `directions`, `find_places` | OpenStreetMap: a route by car, on foot or by bike with distance, typical time and turn-by-turn steps, and places of a kind or name near somewhere, nearest first. `home` is the address in the account's About me | nothing |
| `notes_search`, `notes_read`, `notes_list`, `notes_write` | the account's notes vault, a folder of Markdown files: search, read, list, and add to, create or replace a note (a replaced note's old text is kept in `.history`) | nothing |
| `remember`, `recall`, `forget` | facts worth keeping between chats, per account; the newest are put in front of the model at the start of each chat | nothing |
| `paperless_search`, `paperless_read` | a Paperless-ngx archive: full-text search with tag, correspondent, type and date filters; a document's text and details, and the file as a link | a Paperless-ngx URL and a token |
| `music_play`, `music_control`, `music_players`, `music_search` | **Music Assistant**: play a song, album, artist, playlist or station from YouTube Music and its other services on the home's speakers, TVs and casts; pause, skip, volume; what each player is playing | a Music Assistant URL and token |
| `browser_navigate`, `browser_snapshot`, `browser_click`, `browser_type`, `browser_fill_form`, … (11) | Microsoft's **Playwright MCP**: a real browser per account that stays open between calls and keeps its sign-ins | Docker, and the Interactive Browser switch |
| `github_issue_read`, `github_search_code`, `github_pull_request_read`, `github_actions_list`, … (15) | GitHub's official **MCP server**: issues, pull requests, code search, files and Actions, as the account's own GitHub user | the account's own GitHub token |
| `resolve_library_id`, `query_docs` | **Context7**: current documentation and code examples for a library | the Library Docs switch |
| `email_search`, `email_read`, `email_folders` | search the account's own mailbox (Gmail-style queries: `OR`, `from:`, `subject:`, `newer_than:30d`, on any IMAP server), read a message in full with its attachments' names, list folders; read-only, nothing is marked read | a mailbox connected under Lumen Settings → Email |
| `find_trips` | the account's flights, found in its mail: every flight number in recent travel email (airline confirmations, check-in reminders, travel-agency itineraries and their calendar attachments) with its date, confirmation codes and the itinerary text around it, soonest first, with live FlightAware status for flights in the next two weeks; one call answers "when does my flight leave?" | a mailbox connected under Lumen Settings → Email |
| `flight_status` | a flight's live status from FlightAware: scheduled, estimated and actual gate and runway times in each airport's local time, terminals, gates, delays, cancellation or diversion, aircraft | nothing |
| `send_email` | plain-text mail from the account's own mailbox when one is connected, otherwise through the deck's SMTP server; never offered to scheduled tasks | a connected mailbox or SMTP settings |
| `track_packages` | the account's packages, from its order and shipping mail: merchant, items, status (out for delivery, delayed, shipped, delivered, probably delivered), expected date, carrier, tracking number and link, newest news per package | a connected mailbox |
| `find_receipts` | receipts and invoices in the mail: merchant, date, total, order or invoice number, PDF attachments | a connected mailbox |
| `save_receipt_to_drive` | files receipt emails in a Drive folder (Receipts by default): the email as a Google Doc named date, merchant and total, plus its PDF or image attachments; a receipt already filed is skipped | a connected mailbox and Google |
| `calendar_events` | events on every calendar the account shows in Google Calendar, for a day, a span or a text search | Google |
| `calendar_create_event`, `calendar_update_event`, `calendar_delete_event` | add, change or remove events (timed or all-day, attendees, reminders) | Google |
| `add_trips_to_calendar` | puts the flights `find_trips` finds on the calendar with FlightAware's times, airports, gates and confirmation code; a flight too far out for FlightAware goes on as an all-day event and is given its times on a later run; flights already there are skipped (`find_trips` marks them `on_calendar`) | a connected mailbox and Google |
| `drive_search`, `drive_read` | search Drive by name and content; read a Doc, every tab of a Sheet, Slides, a PDF or a text file as text | Google |
| `doc_create`, `doc_append`, `sheet_append` | a new Google Doc from Markdown; text added to the end of a Doc; rows added to a Sheet | Google |
| `contacts_search` | Google Contacts, plus people the account has emailed: names, addresses, phones, organization, birthday | Google |
| `morning_brief` | the day in one call: today's calendar and tomorrow's first event, flights today or tomorrow with live status, packages due or out for delivery, important unread mail from the last day, and the weather for a place | a connected mailbox or Google |

**Email.** Each account connects its own mailbox under **Lumen Settings →
Email** (or the account menu → **Account · Email · Google**): the address and an *app password* (Gmail: Google
Account → Security → 2-Step Verification → App passwords; iCloud, Yahoo
and Outlook have the same). Servers fill themselves in for Gmail, Outlook,
iCloud, Yahoo and Fastmail; others take an IMAP and an SMTP host. The deck
signs in before saving, keeps the settings in `mail_accounts.json` in the
data directory (mode 0600), and only that account's chats are offered the
email tools, on the web and in the phone app, so no other account can read
the mailbox. Folders are opened read-only and bodies fetched with PEEK, so
reading never marks mail read. `send_email` asks before it runs in a chat
(the phone app asks first too) and is never handed to a scheduled task;
reading is fine there ("every morning at 7, list today's flights and their
status"). Deleting the account disconnects its mailbox. Ask things like
"what are my upcoming flights, and are they on time?" or "did the
plumber reply?".

**Google.** Each account connects its own Google under **Lumen Settings →
Google** (or the account menu → **Account · Email · Google**) and signs in
on Google's page; the deck keeps only a refresh token, in
`google_accounts.json` in the data directory (mode 0600), and only that
account's chats are offered the Google tools. The deck owner sets up the
OAuth client once: in Google Cloud Console make a project; enable the
Google Calendar, Drive, Docs, Sheets and People APIs; configure the OAuth
consent screen as External and **Publish** it (an app left in Testing
loses its sign-ins after 7 days; an unverified published app only shows
a warning at sign-in, fine for personal use); then create an OAuth client
of type *Web application* whose redirect URI is the deck's public https
address + `/api/google/callback` (for example the ngrok address). Enter
the client ID, secret and that redirect URI on **Lumen Settings → Google**
(admins see a Deck setup form there) or under **Settings → Tool
Integrations**. The deck asks for Calendar (read and write), Drive (read
everything, write only the files it makes), Docs, Sheets and Contacts
(read). Tools that create, change or delete (`calendar_create_event`,
`calendar_update_event`, `calendar_delete_event`, `add_trips_to_calendar`,
`doc_create`, `doc_append`, `sheet_append`, `save_receipt_to_drive`, and
`send_email`) are listed as `confirm` in `GET /api/tools`, so clients ask
before running them, and scheduled tasks never get them. Disconnecting (or
deleting the account) revokes the grant at Google.

**Morning brief.** `morning_brief` gathers the day in one call, so a
schedule like "every day at 7:00, give me my morning brief for Republic,
MO" (`schedule_task`) or the phone app's own morning routine needs a
single tool call to speak it.

**Maps.** `directions` and `find_places` use the services
openstreetmap.org itself uses (Nominatim to find places, the FOSSGIS OSRM
servers to route), free and without a key. Travel times have no live
traffic, and places carry no opening hours or ratings. Both services ask
for light use; point the two settings under Tool Integrations at servers
of your own for more.

**Notes.** Each account has a vault at `notes/<account>/` in the data
directory (or under the Notes Directory setting): plain Markdown files in
folders, which is also what an Obsidian vault is. Open or sync that
folder as a vault in Obsidian and Lumen reads and writes the same notes.
`today` is the day's note under `Daily/`. One account's tools cannot
reach another's vault.

**Memory.** When someone shares something lasting, or asks Lumen to
remember it, the model saves one sentence with `remember`. The newest
memories are added to the system message of each new chat and of
scheduled tasks, and `recall` searches the rest. **Lumen Settings →
Memory** lists them, deletes any, and has the switch that keeps them out
of the system message. Memory is per account.

**Paperless-ngx.** Set the archive's address under Settings → Tool
Integrations. Each account adds its own Paperless token under **Lumen
Settings → Connections** and sees what that Paperless user may; a shared
token in Settings serves accounts without one.

**Music Assistant.** The `music_*` tools drive a
[Music Assistant](https://www.music-assistant.io) server, which streams
YouTube Music, Spotify, radio and local files to the players it finds on
the network. Run it with host networking so it can find them:

```bash
docker run -d --name music-assistant --restart unless-stopped --network host \
    -v ~/.local/share/neuraldeck/music-assistant:/data ghcr.io/music-assistant/server:latest
# YouTube Music also needs this helper beside it:
docker run -d --name bgutil-provider --restart unless-stopped --init \
    -p 127.0.0.1:4416:4416 brainicism/bgutil-ytdlp-pot-provider
```

Open `http://<this machine>:8095`, create its admin user, and make a
long-lived token under Settings → Profile; enter the address and token
under the deck's Settings → Tool Integrations. Add YouTube Music under
Music Assistant's Settings → Music Sources: it needs YouTube Music
Premium and the login cookie its own page explains how to copy. The
players belong to the household, so these tools are offered to every
account with Lumen, and "play some jazz in the kitchen" names a player by
any part of its name.

**MCP servers the deck runs.** Three tool sets come from real MCP
servers, with the deck as the client (`mcphost.py`), so they work from
the dashboard, the phone app and anything else that uses the deck's
tools, with nothing to set up in a browser:

* **Playwright MCP** (`mcr.microsoft.com/playwright/mcp`, pinned) runs in
  a Docker container, one per account, started on first use and closed
  after ten idle minutes. Its profile is kept in `browser/<account>/`, so
  a site stays signed in between chats. Every action answers with a
  snapshot of the page. The deck only lets it open public addresses, and
  leaves a page that leads to a private one; this is a check on where
  the browser goes, not a firewall around the container. Its tools are
  never offered to scheduled tasks. **Lumen Settings → Connections** has
  the button that closes it and wipes the profile.
* **GitHub's MCP server** (`api.githubcopilot.com/mcp/`) is used with the
  token each account saves under Connections, so every call acts as that
  GitHub user with that token's permissions. A fine-grained token limited
  to chosen repositories is the safe choice. Opening or changing an issue
  and commenting ask first and are never offered to scheduled tasks.
* **Context7** (`mcp.context7.com`) needs no key; one from a free account
  raises its rate limit. What a model asks is sent to context7.com.

Only a chosen subset of each server's tools is offered, since every tool
costs prompt on every turn; a tool outside it cannot be called.

They sit beside llama-server's built-ins, the JavaScript sandbox and any
MCP servers under **Chat Settings → Tools**, where each can be unticked
and marked "always allow". The first call of each tool in a chat asks
before it runs. Scheduled tasks run with no browser, so their tool calls
do not ask; a task is saved as a chat titled with a clock, and its last
result shows in `list_tasks`.

Two switches control tool calling as a whole:

* **Universal Tool Calls** under **Settings → Chat Tools** is the master
  switch for the platform: off, no model is offered any tool, whatever
  the chat or the user chose. On by default.
* The **wrench button** in a chat's toolbar turns tools off for that one
  conversation (on by default, remembered with the chat). It shows as
  locked while the master switch is off.

`web_search` and `news` are offered only once a provider is set up. A
Brave key (free plan) goes in **Settings → Chat Tools**; config.json
becomes readable only by your user the moment it holds any secret. A
SearXNG instance needs `json` in the `formats` list of its settings.yaml
(there is a recipe under [How-to recipes](#how-to-recipes)). `fetch_url`
refuses private, loopback and link-local addresses, so a model cannot
be steered into reading the deck's API, the proxy or anything on the LAN.

For `generate_image`, export a workflow from ComfyUI in API format, put
the strings `{prompt}`, `{negative}`, `{seed}`, `{width}` and `{height}`
where those values go, and name the file under **Settings → Chat Tools**.
Images, clips and files the tools make are kept under
`generated/<account>/` in the data directory and served only to that
account.

**Documents and files.** Ask for "a PDF of this", "a Word document", "a
spreadsheet of the figures" or "save that as a CSV" and the model
writes the content and calls `create_document`, `create_spreadsheet` or
`write_file`; the reply carries a chip that downloads the file under its
own name. Documents are written in Markdown and rendered on the deck:
PDF through fpdf2 with the system's DejaVu fonts when present (any Latin,
Greek or Cyrillic text; CJK needs a font the deck does not ship), Word
through python-docx with real heading, list, quote and table styles so
the file edits cleanly, and HTML as a single styled page. Anything but a
picture or an audio clip is served as an attachment, and an HTML or SVG
file never renders on the dashboard's origin, so a file the model wrote
cannot script the page. Files are limited to 8 MB and a workbook to
200,000 cells.

**Coding.** The model has a workspace: under `workspace/<account>/` in
the data directory, each project is a folder that persists between chats
and that no other account sees. "Start a project called shop and write a
Flask app" makes the folder and the files; "clone owner/repo" brings in a
repository; the model then reads, edits (by exact replacement, like a
careful editor), greps and runs. Everything that executes runs in the
sandbox image, built from `neuraldeck/sandbox/Dockerfile`: Python 3.12
with numpy, pandas, sympy, matplotlib and pytest, Node 24, git, ruff,
black, prettier, shellcheck and sqlite3. The project is mounted at `/work`,
the account's pip packages at `/pkgs`, and the container has no network,
two CPUs, 2 GB, a read-only root and a timeout. Containers run as the
deck's own user, so the files they leave behind are ordinary files of
yours. `install_packages` is the one step with network access: pip installs
wheels only (no setup.py runs) and npm installs with `--ignore-scripts`.
Git clones over https (owner/name means GitHub); commits are made as the
account; `push` is refused until an admin turns on **Allow Git Push** under
**Settings → Chat Tools**, and then uses the GitHub token there for
github.com. "Make a patch" hands back a `.patch` file, "export the project"
a zip. The scratch database lives in `workspace/<account>/.sql/`, one
SQLite file per database name, with `ATTACH` and the file functions
disabled. The browser runs in Playwright's image with a network, since
pages must load, and every request the page makes is checked against
private, loopback and link-local addresses, the same rule as `fetch_url`;
the screenshot shows under the tool row like a generated image. Each tool
is one line in the model's context, so with the whole pack on a model sees
about fifty tools; untick what you do not use under **Chat Settings →
Tools** if a smaller model gets confused.

## Image generation

NeuralDeck generates images the way the hosted assistants do: a prompt
in, a picture out, no node graph. The engine is
[stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp),
the llama.cpp of diffusion: one C++ binary, GGUF weights, a Vulkan
backend that runs on the same GPU and unified memory as your llama-server
builds. Its `sd-server` speaks OpenAI's images API, so once it is
running:

* the proxy relays `POST /v1/images/generations` (and `/v1/images/edits`)
  to it, with the same tokens as everything else, so any OpenAI client
  can make images;
* the **Servers** panel starts, stops and logs it like whisper and TTS;
* the chat's `generate_image` tool uses it, and the picture appears in the
  reply.

**Set it up.** Build with Vulkan and get a model. Z-Image-Turbo is the
one to start with: 6B parameters, 8 steps, FLUX-class output, about
7 GB at Q8.

```bash
git clone --recursive https://github.com/leejet/stable-diffusion.cpp ~/stable-diffusion.cpp
cd ~/stable-diffusion.cpp && cmake -B build -DSD_VULKAN=ON -DCMAKE_BUILD_TYPE=Release && cmake --build build -j
mkdir -p /mnt/models/Z-Image-Turbo && cd /mnt/models/Z-Image-Turbo
hf download unsloth/Z-Image-Turbo-GGUF z-image-turbo-Q8_0.gguf --local-dir .
hf download Comfy-Org/Z-Image-Turbo split_files/text_encoders/qwen_3_4b.safetensors split_files/vae/ae.safetensors --local-dir .
```

Then under **Settings → Image Generation** point **sd-server Binary** at
`build/bin/sd-server`, **Diffusion Model** at the GGUF, **Text Encoder**
at `qwen_3_4b.safetensors` and **VAE** at `ae.safetensors`; the defaults
of 8 steps and CFG 1.0 are right for Turbo. Start **sd-server** from the
Servers panel (the first start loads about 15 GB into memory and takes
about 20 seconds). On a Ryzen AI Max+ 395 with Vulkan, Z-Image-Turbo at
Q8 takes about 50 s for a 1024×1024 image, 25 s at 768×768 and 11 s at
512×512, after a slower first image while shaders compile. Other models stable-diffusion.cpp supports, FLUX, SD3, Qwen-Image
and more, work the same way with their own encoder and VAE files; see its
docs for each.

```bash
curl http://localhost:8080/v1/images/generations -H "Authorization: Bearer $TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"prompt": "a lighthouse at dawn, oil painting", "size": "1024x1024"}' | jq -r '.data[0].b64_json' | base64 -d > out.png
```

**Swapping the text encoder.** Any Qwen3-4B variant can stand in for the
stock encoder, in GGUF or safetensors; set it under **Text Encoder** and
restart sd-server. The encoder is where prompt understanding lives and it
has no filter of its own, but the stock one does flatten some prompts.
[BennyDaBall/Qwen3-4b-Z-Image-Turbo-AbliteratedV1](https://huggingface.co/BennyDaBall/Qwen3-4b-Z-Image-Turbo-AbliteratedV1)
is the Z-Image encoder itself with refusal directions removed, at a
reported KL divergence of 0.0004 from the original; its Q8 GGUF is 4.3 GB,
3.7 GB smaller than the bf16 safetensors, and renders the same prompt and
seed near-identically.

**Your words, verbatim.** When a chat model calls `generate_image`, it
composes the prompt, and chat models tend to soften what they pass on: a
request for an artistic nude comes out as a portrait. The tool tells the
model to pass wording through faithfully, which helps, but the sure way
around it is to skip the model: type `/image <prompt>` in the chat and
the exact text goes to the generator, with `--size 1024x768`, `--seed 7`
and `--neg <text>` as options. An abliterated chat model (several are in
your model list) also stops softening prompts it composes itself.

**Working from a picture.** Attach a photo and ask for "a cartoon of
this", or attach it with `/image cartoon version, bold outlines`, and
the picture goes to sd-server as the starting point (img2img): it is
noised to a chosen strength and redrawn to the prompt, so composition,
pose and colours survive while the style follows the words. The tool's
`source_image` argument takes `last`, `attached` or `generated`; `/image`
has `--from last|attached|generated` and `--strength`. With
Z-Image-Turbo, strength behaves more like a threshold than a dial: up to
about 0.65 the original look survives (good for small changes), 0.75 (the
default) turns a photo into a cartoon, painting or sketch while keeping
the layout, and 0.9 keeps only the rough layout. The deck stretches the
step count so the full default number of steps works on the picture at
any strength; a 768×512 restyle takes about 19 s. The output takes the
source's shape, longest side 1024, unless `--size` says otherwise.
Nothing "looks at" the photo, the model sees pixels plus your words, so
describe the scene in the new style ("cartoon of a golden retriever on a
porch", not "cartoon of this"), and expect a similar person rather than
the same person. A vision model (one with an mmproj file) describes the
photo itself when it calls the tool; a text-only model asks you what the
picture shows first. When the subject must stay recognisably itself, use
an editing model.

**Touch-ups: change one part, keep every other pixel.** "Fix the eyes
and change nothing else" is a different job from a restyle: the rest of
the picture has to come back exactly as it went in. A touch-up does that
by construction. The part to change is a box (`region`); the deck cuts it
out with some of its surroundings, has the model redraw it at working
size, and lays the result back over the untouched original through a
soft-edged mask. Outside the box nothing was ever sent through the model,
so those pixels are the source's own, at the source's full resolution
(the 1024 cap of a restyle does not apply), and the result says what
share of the picture changed. There are three ways to ask:

* **Point at it.** Open a picture full screen, press **Touch up**, drag a
  box over the part and type how it should look. This is the precise way,
  and it works with any chat model selected, or none.
* **Ask in the chat.** A vision model that calls `generate_image` with
  `source_image` and `region` places the box itself. How well depends on
  the model: on one test portrait Gemma 4 put the box on the eyes within
  a few percent of the picture and Muse put it well below them. If the
  wrong part changed, point at it instead.
* **`/image <how it should look> --region left,top,right,bottom`**, the
  box as fractions of the width and height, on the newest picture in the
  chat or the one attached.

With Z-Image the prompt describes the part as it should end up, as a
close-up ("a man's eyes behind black glasses, clear green irises"), not
the instruction and not the whole scene. `--strength` sets how far the
part departs from what was there: 0.6 by default, 0.4 for a subtle fix,
0.85 and up to replace it. A touch-up takes about 25 s. It is inpainting,
so it is at its best on fixes (eyes, hands, a blemish, a colour) and
weaker when something new has to match the scene's focus and light
exactly; a replaced object can look pasted in. An editing model, below,
does the redrawing instead when one is loaded, and takes the prompt as an
instruction. Touch-ups need the Pillow package, which the installer
brings.

**Editing models: keeping the subject.** Instruction-editing models take
the picture as a reference they understand, so "turn this into a
cartoon" keeps the person's face, glasses and shirt, and "put a hat on
the dog" changes only that. stable-diffusion.cpp runs FLUX.1 Kontext,
Qwen Image Edit (2509 and 2511), FLUX.2 Klein, Boogu Image Edit, LongCat
Image Edit and more; each replaces Z-Image as the loaded model and brings
its own weights. The best fit for this stack is
[FLUX.2 Klein 4B](https://huggingface.co/black-forest-labs/FLUX.2-klein-4B):
Apache-2.0, distilled to 4 steps at CFG 1.0, 4.3 GB at Q8, and it uses
the same Qwen3-4B text encoder as Z-Image (the abliterated one included),
so only the diffusion model and a 0.34 GB VAE are new:

```bash
mkdir -p /mnt/models/FLUX.2-Klein-4B && cd /mnt/models/FLUX.2-Klein-4B
hf download leejet/FLUX.2-klein-4B-GGUF flux-2-klein-4b-Q8_0.gguf --local-dir .
hf download Comfy-Org/Flux-2-Klein-4B split_files/vae/flux2-vae.safetensors --local-dir .
```

Under **Settings → Image Generation** point **Diffusion Model** at the
Klein GGUF and **VAE** at `flux2-vae.safetensors`, set **Default Steps**
to 4, turn on **Image Edit Model**, and restart sd-server. With that
switch on, a picture from the chat goes to the model as a reference
instead of an img2img start, strength does not apply, and the prompt is
an instruction; a prompt without a picture still makes a fresh image.
Any OpenAI client gets the same through the proxy's
`POST /v1/images/edits`, which sd-server treats the same way. Going back
to Z-Image is the same settings change in reverse. If quality matters
more than speed, Qwen Image Edit 2511 is the stronger editor, at 20B
parameters plus a 7B Qwen2.5-VL vision encoder and its mmproj file, so
several times the memory and time; Klein 9B sits between the two but
under a non-commercial licence.

ComfyUI is still supported as the chat tool's fallback: when sd-server is
not running but a workflow file is set, `generate_image` uses that; it
takes a prompt only.

## Prompt Lab

Pick a running model (or *auto* for the default instance), set the
temperature and max tokens, optionally a system prompt, and press **Send**
(or Ctrl+Enter). The reply streams in, with any thinking shown in its own
pane and code blocks carrying copy buttons. The panel beside it shows:

* **TTFT**: time to first token;
* **prefill** and **decode** throughput in tokens per second;
* **draft acceptance**, when speculation is active;
* the prompt and completion token counts.

llama.cpp reports exact timings with each response. For backends that
don't (vLLM), the numbers are measured in the page from the stream, and
marked as such. Every Prompt Lab run is added to the benchmarks.

## Benchmarks

* **Run standard bench** sends a fixed ~250-word prompt at temperature 0
  with 320 max tokens to the chosen model, so runs are comparable. With
  one model running, it's selected automatically.
* Runs come from three sources: the Prompt Lab, the standard bench, and a
  collector that reads each llama-server's log, so requests from **any
  client** are measured too.
* The chart shows **medians per model × backend × speculation setting**,
  with decode and prefill each on their own scale. Where the machine
  reports a power mode (see [Fans](#fans)), every run records it and
  runs in different modes are kept apart. Filter by backend and
  model, or show standard runs only.
* **Baseline.** Press **Set** on one row of a model (a backend,
  speculation setting and power mode) and the model's other rows show
  time to first token, prefill and decode as a percentage faster or
  slower than it, green for better and red for worse. That is how to
  read off what a new build, a draft head or a power mode is worth.
  **★ Baseline** on the marked row clears it. One baseline per model,
  kept in `bench_baselines.json`.
* The runs table lists every record, newest first. **✕** deletes a run,
  with a few seconds to undo.

History is kept in `bench.jsonl` in the data directory, capped at the
newest 5,000 runs.

Hover a column label for what it measures.

### Code benchmark

The standard bench is one short prompt at an empty context. Coding is
different: prompts carry whole files, answers repeat code already in the
prompt, and follow-up turns reuse a long context. `bench/code_bench.py`
runs six such tasks against a llama-server, built from this repo's own
source (pinned to one commit, so runs stay comparable):

| Task | What it is |
| --- | --- |
| `new` | write a module from a short spec |
| `tests` | write pytest tests for a ~1.5k-token file |
| `fix` | find and fix two bugs planted in that file |
| `edit` | add a rule to a ~2.5k-token file and return the whole file (mostly copying) |
| `repo-qa` | answer with code over three files, ~20k tokens of context |
| `follow-up` | a second turn on that context (prompt cache reuse) |

Each run starts a fresh session, so files are read as in a new chat.
Per task it reports context size and how much was cached, prompt reading
speed, time to first token, writing speed, draft acceptance and wall time;
then the session total and the **effective** rate: generated tokens per
second of waiting, prompt reading included. The model's own sampling is
used with a fixed seed (`--greedy` for temperature 0), at most 3,000
tokens per answer.

```bash
python bench/code_bench.py                         # the server on :8081
python bench/code_bench.py --port 8082 --runs 2 --save a.json --label "n=3"
python bench/code_bench.py --compare a.json b.json # side by side
```

Requests show up in the Benchmarks tab as traffic, like any client's.

## Music

The **Music** tab makes songs with [ACE Music V1 Flash](https://github.com/ACE-Music/ACE-Music-V1-Flash),
the way Suno-style apps work:

* **Simple**: describe the song in a line ("an upbeat pop song about a
  golden retriever who loves the beach", or pick an idea chip) and press
  **Create**. A chat model that is serving on the deck writes the title,
  the style and the lyrics with section tags, and ACE Music sings them.
  **Instrumental** gets a style and no words.
* **Custom**: your own lyrics, a **Style of music** (genre, instruments,
  voice, mood, tempo; the chips add common ones) and a title. **✨ Write
  Lyrics** has the chat model write them for the style and title; Create
  with the lyrics box empty does the same.
* **Lyrics by** picks the chat model that writes: the ones serving now,
  and, for accounts that may launch models (admins and Dashboard access),
  every installed chat model. One that is not running is started when it
  is first needed, beside the models already loaded and with its saved
  launch settings, as **Launch** on the Dashboard would; the launch's
  progress shows under the picker, and a model that does not fit in
  memory is refused with the reason. **Lyrics Model** under Settings →
  Music sets the default; otherwise the first chat model serving.
* **More options**: length and tempo (sliders; all the way left is Auto,
  the model chooses), key and seed.
* **Takes**: 1 or 2. The choice is remembered.
* The text boxes grow with what is in them. The music model reads lyrics
  and style together, 4,000 characters: the count above the lyrics shows
  the room left and turns red when the end would be cut off. The style
  takes up to 1,000. Lines in square brackets (`[Verse 1]`, `[Vocal: soft,
  breathy]`, `[Strings swell]`) direct the song and are not sung. A pasted
  song sheet that ends with "Song Title: … Style Prompt: …" has those
  moved to the Title and Style boxes.

With two, each Create makes **two takes** at once, with consecutive seeds. They
appear at the top of the library with their progress (planning, melody,
composing, rendering), and the first starts playing as soon as its audio
renders. The player bar at the bottom has play/pause, previous/next
through the library, seeking and volume; a song still being made plays
live, and switches to its finished file when it is done.

Click a song for its page: cover, style, tempo, key, seed and lyrics,
and:

* **Rename** (edit the title), **Like**, and downloads as MP3, WAV or FLAC.
* **Remix**: a new take with the same style and lyrics and a new seed.
* **Rewrite from 1:23**: play the song, pause where it should change, and
  ACE Music keeps everything up to there and writes the rest again.
* **Reuse Prompt**: puts the style, lyrics and title in Custom to adjust.
* **Delete** (also 🗑 on each card), after a confirmation; a song still
  being made is stopped first. ACE Music cannot delete a song while it
  runs, so the deck moves it to a hidden `deck:trash` workspace, where
  nobody can open it, and removes its files the next time it starts the
  music service.

### Matching a song, and song analysis

**Match** (the third mode beside Simple and Custom) makes songs that sound
like one you already have:

1. **Upload a Song** (mp3, wav, flac, m4a, ogg or opus, up to 200 MB; or
   drop it on the list), or open one of your own songs and press **Use as
   Reference**. The deck measures it: tempo, key, tonal balance, timbre,
   loudness and dynamics, stereo width and how its energy moves. With
   Demucs installed it then separates the song into vocals, drums, bass,
   guitar, piano and the rest, measures how much of the mix each part is
   and the singer's pitch range, and has the whisper service write down
   the words. A three-minute song takes about a quarter of a minute to
   measure and a minute or two more for the parts.
2. **✨ Build a Song Like This** hands those measurements, the file's
   tags, the words heard and your own note to the **Lyrics by** model,
   which writes a style for the music model and a theme for new lyrics.
   Style, title, tempo, key and length go into Custom to check and edit.
   With no chat model running the style is the bare measurements in
   words.
3. **Create**. The takes are linked to the reference (the **Matching …**
   chip above Create; ✕ ends it), measured when they finish, and each
   card shows its **% match**.
4. The song's page shows the **likeness** by aspect (tempo, key, tonal
   balance, timbre, loudness and dynamics, stereo width, energy over
   time, rhythmic density, length and, when both songs have stems, the
   arrangement and the voice's register), and what to change to get
   closer. **✨ Refine Style for the Next Take** has the chat model
   rewrite the style to push those differences the right way and pins the
   reference's tempo, key and length; Create again and compare.

**Keep its melody** on the Matching chip makes the takes covers: ACE
Music's SheetSage2 transcriber writes the reference's vocal melody,
instrumental melody and chords down as a score (about a minute on the
CPU, once per reference), and the music model follows that score with
your style, voice and lyrics; the score's own tempo and key replace the
estimates. The box appears once the transcriber is set up, as ACE Music's
docs/COVER.md describes (its weights are CC BY-NC 4.0, non-commercial):

```bash
mkdir /mnt/models/sheetsage2 && cd /mnt/models/sheetsage2
hf download m-a-p/SheetSage2 --local-dir SheetSage2
hf download m-a-p/MERT-v2-FullSong --local-dir MERT-v2-FullSong
uv venv --python 3.11 .venv
uv pip install --python .venv/bin/python torch==2.8.0 torchaudio==2.8.0 -r SheetSage2/requirements.txt \
  --extra-index-url https://download.pytorch.org/whl/cpu --index-strategy unsafe-best-match
acemusic sheetsage2 /mnt/models/sheetsage2      # with the music service running
```

Without it, what is matched is the sound: the measurements cannot carry
a melody or the words, and the lyrics are written new from the theme. A model that
only reads numbers cannot name instruments either, so the description
leans on the stems; without Demucs it stays general.

Every finished song's page also has an **Analysis** section, with
**Analyze** for the measurements above, **Deep Analysis (Stems)** for the
parts (each playable on its own), and **Compare with…** to score it
against any reference. With [DeSuno](https://github.com/MuchDevSuchCode/DeSuno)
installed, the analysis includes its verdict on whether the audio looks
machine-made, with p(AI), the evidence in bits and every finding behind
it, and the deep pass adds DeSuno's stem inspection report, calibrated on
its three bundled human recordings (separated once, on the first deep
pass). References are per account, 60 at most; analyses are kept under
`<songs folder>/analysis`. One analysis runs at a time, on the CPU, and
the stems pass is refused when less than 3 GB of memory is free.

```bash
git clone https://github.com/MuchDevSuchCode/DeSuno.git ~/DeSuno
cd ~/DeSuno && python3 -m venv .venv
.venv/bin/pip install torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install demucs numpy scipy soundfile      # ffmpeg must be on PATH
```

`~/DeSuno` and its `.venv` are found on their own (**DeSuno Folder** and
**Analysis Python** under Settings → Music). Without DeSuno, songs are
still measured and matched by any python with numpy, with no verdict and
no stems.

Each account has its own library (a workspace in ACE Music's library,
named `deck:<account>`), with search and sorting. Music is a view like the
others, so an admin can give or withhold it per account. Songs are 48 kHz
stereo, up to 10 minutes; a 40-second song with vocals takes about a
minute and a half here, both takes together, after the lyrics are written.

The tab drives ACE Music's `acemusic` service, which the deck starts (the
**Start Music Service** button, or the Servers panel) and relays to; it
listens on 127.0.0.1 only, so it is reached through the deck's sign-in.
The deck keeps finished songs' files in memory (up to 400 MB), because the
service encodes an MP3 again on every request.

### Setting it up

```bash
git clone https://github.com/ACE-Music/ACE-Music-V1-Flash.git ~/ACE-Music-V1-Flash
cd ~/ACE-Music-V1-Flash
cargo build --release --locked              # the acemusic program (Rust 1.89+)
# the inference environment; on Linux with an AMD GPU (ROCm), as its INSTALL.md says:
uv venv --python 3.14
uv pip install "vllm==0.34.0rc1.dev1108+gf8b29fab4.rocm100" \
  --extra-index-url https://wheels.vllm.ai/rocm/f8b29fab414884206460fe63b983ca34fc6e3e9b/rocm100/
uv sync --inexact
# the models (about 10 GB: lm/, dit/, decoder/)
hf download ACE-Music/ACE-Music-V1-Flash --local-dir /mnt/models/ACE-Music-V1-Flash \
  --include "lm/*" --include "dit/*" --include "decoder/*" --include "*.json"
```

Then under **Settings → Music** set **Music Models Folder**. The program is
found at `~/ACE-Music-V1-Flash/target/release/acemusic` (or `acemusic` on
`PATH`), and its python in that checkout's `.venv`. NVIDIA and Apple
machines use the other install lines in ACE Music's INSTALL.md.

On an APU with shared memory (Strix Halo), the card reports only its small
dedicated VRAM and `acemusic` would plan for its slow low-memory mode; set
**Plan for GPU Memory** to `16`. Give vLLM a small fixed share too, since
it otherwise takes a fraction of all the shared memory: **Extra acemusic
Args** `--gpu-memory-utilization`, `0.1`, `--kv-cache-memory-bytes`,
`2147483648`.

## Abliteration

The **Abliteration** tab runs [Heretic](https://github.com/p-e-w/heretic)
on a model. Heretic finds the direction in a model's activations that
goes with refusing and removes it from the weights, without training. It
tries many settings (trials), and scores each one two ways: how many of
100 test prompts the model still refuses, and how far its answers to
harmless prompts have drifted from the original (KL divergence; lower is
closer). Fewer refusals costs more drift, so at the end there is not one
winner but a short list of trials, each the best at some balance, and you
choose.

NeuralDeck does not contain Heretic. It runs the `heretic` program you
install, as a separate process, and reads its output and its checkpoint
file. Heretic is AGPL-3.0 and its repository is archived (read-only, last
release 2.1.0); the tab was written against 2.1.0.

**Install Heretic** in a Python environment of its own, with a PyTorch
that suits your hardware, then `pip install heretic-llm`:

```bash
python3 -m venv ~/heretic/.venv
~/heretic/.venv/bin/pip install torch          # the build for your GPU; see pytorch.org
~/heretic/.venv/bin/pip install heretic-llm
```

The tab finds `~/heretic/.venv/bin/heretic` or a `heretic` on `PATH` by
itself; anywhere else, name it in Settings → Abliteration.

**Running a job**

1. Choose a model. The list holds the safetensors (Hugging Face format)
   models in your model folders; **A Hugging Face repository…** takes an
   `owner/name`, which Heretic downloads into the Hugging Face cache. A
   GGUF cannot be used: Heretic needs the original weights.
2. Set the number of **Trials** (10 to 1000; Heretic's default is 100),
   whether to load at full precision or in 4 bits (bitsandbytes, GPU
   only), whether to run on the **GPU** or the **CPU**, and a name for
   the new model (default: the model's name with `-heretic`).
3. **Start**. The job's card shows the trial it is on, the last trial's
   scores and Heretic's estimate of the time left. **Show Log** shows
   Heretic's own output. One job runs at a time.
4. When the trials are done the card lists the best ones. **Save This
   One** has Heretic load the model again, apply that trial and write a
   full merged model to the folder in **Save Modified Models To**
   (default: the download directory). It is then in the model list like
   any other safetensors model. You can save more than one trial; each
   save writes over the last unless you start a job with another name.

**Stop** interrupts a job; the finished trials are kept, and **Resume**
continues from them. A dashboard restart ends a running job the same
way. **Delete Job** removes the trials and the log, never a saved model.

Things to know:

* Heretic loads the whole model at full precision, next to whatever else
  is loaded, and does not share memory with the servers on the Dashboard.
  The tab refuses to start a local model that does not fit in free
  memory; stop a model first. A repository's size is not known before
  the download, so that check is skipped for those.
* Time grows with the model and the trial count: minutes for a
  100-million-parameter model, many hours for a large one. The CPU
  choice works for small models and is otherwise very slow.
* The result is in safetensors. To serve it with llama.cpp, convert it
  to GGUF with llama.cpp's `convert_hf_to_gguf.py`; vLLM serves it as
  it is.
* The first run downloads Heretic's two prompt sets from Hugging Face
  (`mlabonne/harmless_alpaca`, `mlabonne/harmful_behaviors`).
* A model changed this way answers requests the original was trained to
  refuse. What it is then used for is on you.

Each job lives in `<data dir>/abliterate/<id>/`: its settings
(`config.toml`), Heretic's log and the trial checkpoint.

## Android app

Lumen, the native Android client (Kotlin, Jetpack Compose), lives in its
own repository: **[MuchDevSuchCode/lumen-android](https://github.com/MuchDevSuchCode/lumen-android)**.
It is laid out like the Gemini app and talks to this proxy's `/v1` API
(with a proxy token once one exists) and to the dashboard's `/api`: the
models and their sampling settings, the deck's tool pack and image
generation, chats shared with the web Lumen tab per account, voice turns
and Live, an assistant overlay that can read the screen, a quick-settings
tile and widget, reminders, and favorite and locked chats. Building and
installing it are covered in that repository's README.

## Using the proxy

Point any OpenAI-compatible client at **`http://localhost:8080/v1`** (or
the machine's address from elsewhere on your network). Until you generate a
token there's no API key, and clients that insist on one can send any value.
Once a token exists (see [Proxy auth tokens](#proxy-auth-tokens)) every
request must carry one, as `Authorization: Bearer <token>` or `x-api-key`.

### Endpoints

| Endpoint | Behavior |
| --- | --- |
| `POST /v1/chat/completions` | routed by `model`. `input_audio` parts are transcribed; `video_url` parts become frames for vision models |
| `POST /v1/messages` | the Anthropic Messages API, routed the same way (llama-server and vLLM both speak it). A reasoning effort (`output_config.effort`, as Claude Code sends; `reasoning_effort` on chat completions) is fitted to the llama-server: dropped when the model was launched with thinking off, and otherwise moved to the nearest level its chat template takes (Qwen4 takes low/high/xhigh, so `medium` becomes `high` and `max` `xhigh`). Templates such as Qwen4's raise on anything else, which Claude Code reports as "Context limit reached" |
| `POST /v1/messages/count_tokens` | Anthropic token counting |
| `POST /v1/completions`, `/v1/embeddings`, `/v1/responses`, `/v1/rerank` … | routed by `model` when the body names one. An embedding server (started with `--embeddings`) answers only `/v1/embeddings`: chat, completions and messages naming it get a 400, and requests without a model never fall back to it |
| `POST /v1/multimodal` | one multipart form with `text`, `images`, `videos`, `audio`, `system`, `model` and `stream` fields |
| `POST /v1/audio/speech`, `GET /v1/audio/voices` | relayed to the TTS backend |
| `POST /v1/audio/transcriptions` | OpenAI's speech-to-text API (multipart `file`, plus `language`, `prompt`, `response_format`), relayed to whisper-server |
| `POST /v1/images/generations`, `POST /v1/images/edits` | OpenAI's image API, relayed to sd-server (see [Image generation](#image-generation)) |
| `GET /v1/models` | every model being served, across all instances |
| `POST /api/chat`, `/api/generate`, `/api/embed`, `/api/embeddings`, `/api/show`; `GET /api/tags`, `/api/ps`, `/api/version` | Ollama's API, for clients that speak nothing else (see [Ollama clients](#ollama-clients)) |
| `GET /neuraldeck/metrics` | the proxy's own request and token counters in Prometheus format (see [Usage](#usage)) |
| `POST /mcp` | the proxy as an MCP server: tools to list the models, ask one a question, read usage and, if allowed, load and stop models (see [MCP server](#mcp-server)) |
| `GET /props`, `GET /health` | the default instance's properties; the proxy's health |
| anything else | relayed to the default llama-server untouched |

### Ollama clients

An app that only knows how to talk to Ollama can use the proxy as its
Ollama server: give it the proxy's address (`http://<host>:8080`) where
it asks for the Ollama host. Requests are translated to the OpenAI calls
the proxy already routes, so model matching, aliases, routers, load on
request, remote servers and the usage tally all apply.

* **Works:** chat and generate (streamed or not), images, tools and
  tool results, `format` (`"json"` or a JSON schema), `think`, the
  common `options` (`temperature`, `top_p`, `top_k`, `min_p`, `seed`,
  `stop`, `num_predict`, the penalties), embeddings (`/api/embed` and
  the older `/api/embeddings`), and listing (`/api/tags`, `/api/ps`,
  `/api/show`). Aliases and routers are listed as models.
* **Not through this API:** `pull`, `delete`, `create`, `copy` and
  `push` answer 501, since models are downloaded, launched and removed
  in the dashboard. `num_ctx` is ignored (the context size is set at
  launch), `keep_alive` never stops a model, and sizes and digests in
  listings are empty.
* **Tokens:** once the proxy requires a token, the client must send it
  as `Authorization: Bearer <token>`. The official clients take extra
  headers (`ollama.Client(host=..., headers={...})`); an app with no
  place for a key cannot connect until it has one. `/api/version` is
  answered without a token so a client can see the server is there.

### MCP server

The proxy is also a Model Context Protocol server, at `/mcp`
(Streamable HTTP, a proxy token as the bearer key). An agent
connected to it can see what this machine serves and hand work to it.

| Tool | What it does |
|---|---|
| `list_models` | every model on disk with its size and whether it is serving, models on remote servers, aliases and routers, and the GPU memory in use and free |
| `ask_model` | sends one prompt (and an optional system prompt) to a served model, alias or router and returns the answer |
| `usage` | the token tally of the last N days, per caller and per model |
| `load_model` | starts a model that is on disk, with its saved launch settings, and waits until it is ready. With `make_room` it may first stop the least recently used models |
| `unload_model` | stops a model this dashboard is serving. Refused while it is in the middle of an answer, unless `force` |

`load_model` and `unload_model` are offered only after **Let MCP
clients load and stop models** is ticked under Settings → Routing,
because any proxy token can call the endpoint. They never stop a
pinned model or an embedding server to make room, and never touch a
model that something other than this dashboard started. What they do
is written to the load-on-request log on the same page, and each tool
call is logged by the proxy with the token's name. `ask_model` is
counted under [Usage](#usage) like any other request.

**Memory is never overcommitted.** Before a launch the deck works out what
the model will take: its weights, plus what its context costs. The first
time that is an estimate; after a model has loaded once, what it really
took is remembered (`footprints.json`) and used instead. A launch that
would not fit in what is free, less an 8 GiB reserve, is refused, or other
models are stopped first where that is allowed, and the check is made
again after they have gone. And whatever was estimated, a load is watched
while it runs: if it takes the machine's available memory below 6 GiB it
is killed at once and reported as not fitting. That stop cannot be
forced past. Running out of memory on shared GPU memory does not fail
cleanly, it can hang the GPU driver until a reboot, so the load is
stopped before that point rather than diagnosed after it.

```bash
# Claude Code
claude mcp add --transport http neuraldeck http://localhost:8080/mcp \
  --header "Authorization: Bearer nd_your_token"

# Codex (it reads the token from the environment variable you name)
codex mcp add neuraldeck --url http://localhost:8080/mcp \
  --bearer-token-env-var NEURALDECK_API_KEY
```

The endpoint keeps no session and opens no event stream: each call is
one request and one JSON answer. The dashboard does the starting and
stopping, so it must be running for those two tools.

### Cloud models: your own OpenAI, Claude and Gemini keys

Each dashboard account can save its own API key for OpenAI, Claude
(Anthropic) and Gemini: account menu → **Account · Email · Google** →
**Cloud Models**. A key is checked with its provider when it is saved.
From then on that provider's chat models are:

* in Lumen's model picker for that account, marked with the provider's
  name, beside the models served here;
* in `/v1/models`, and routable by name, for requests made with that
  account's own proxy token (the one its apps get at sign-in). A plain
  named token, or no token, gets no cloud models.

They belong to the account alone. Another account neither sees them nor
can ask for one, and the account whose key it is pays for what it sends.
Keys live in `provider_keys.json` (mode 0600) in the data directory, are
not part of a settings export, and are never sent back to a browser: the
dialog shows the last four characters.

Things to know:

* A message to a cloud model leaves this machine: the whole conversation
  goes to the provider. Nothing is sent to a provider unless you pick one
  of its models (or name one in a request).
* The proxy sends a provider your key and the request body, and none of
  the caller's headers. It strips the fields a hosted API refuses:
  llama-server's own, and the sampling settings (temperature, top_p and
  the rest), which the current Claude and the reasoning GPT models reject.
  For OpenAI, `max_tokens` is sent as `max_completion_tokens`.
* Lumen and other chat-completions clients reach Claude through
  Anthropic's OpenAI-compatible endpoint, which does not return the
  model's thinking and has no prompt caching. A client that speaks the
  Anthropic format (`/v1/messages`) is relayed to Claude's own API
  unchanged; that format reaches Claude models only.
* Requests are counted in the usage tally under `OpenAI/…`, `Claude/…`
  and `Gemini/…`. What they cost is on the provider's own page.
* A provider's model list is kept for 15 minutes per key.
* A Claude Max, Ultra or Team plan includes monthly API credits, claimed
  on claude.ai under Settings → Billing; a key from that Console
  organization then spends those first. A ChatGPT or Gemini app
  subscription does not cover API use.
* `NEURALDECK_CLOUD_OPENAI_BASE`, `NEURALDECK_CLOUD_ANTHROPIC_BASE` and
  `NEURALDECK_CLOUD_GEMINI_BASE` point a provider at a gateway that
  speaks the same API.

### Claude Code as a chat tool

The `claude_code` tool lets the model you are chatting with ask Claude
one question through the Claude Code program installed on this machine
(`claude -p`), on your own Claude plan. It is for a second opinion or a
harder problem, from a local model.

* **Each account uses its own sign-in.** The Account dialog, under
  **Claude Code**, shows a command to run once in a terminal on this
  machine; it is Claude Code's own `claude auth login`, into a folder
  that belongs to your account (`claude-code/accounts/<name>` in the data
  directory). NeuralDeck runs the unmodified program and tells it which
  folder to use; it never reads or stores the sign-in.
* The account named in Settings → Tool Integrations → **Claude Code
  Account** uses this machine's existing sign-in (`~/.claude`) instead.
* The tool is offered only to an account that is signed in, and Lumen
  asks before each call.
* Claude gets only the prompt the chat model writes. It runs with no
  tools (no shell, no files, no MCP servers) in an empty folder, so a
  chat cannot reach this machine through it. At most two calls per
  account run at once; one may take up to ten minutes.
* This is Claude Code under your own plan, which Anthropic's terms allow
  for the account holder. It is deliberately not offered through the
  proxy's API or to scheduled tasks.

### How `model` is matched

Names are compared ignoring case, with `.` and `_` treated like `-`, and a
trailing `.gguf` dropped.

1. **An exact match wins.**
2. Otherwise, a model whose name **extends the request at a `-`** matches,
   but only if **exactly one** does. `gemma-4-26B` would find
   `gemma-4-26B-A4B-it-UD-Q4_K_XL` if it's the only one, but
   `Ternary-Bonsai-2-27B` with both `…-PTQ1_0` and `…-PQ2_0` running is
   ambiguous and returns a 404 that lists both.
3. Partial words never match: `Orca` doesn't find `OrcaSAQ-2-27B`.
4. With **strict model routing** on (the default), a name nothing is
   serving is a 404 that lists what *is* serving. With it off, such
   requests go to the default instance, which misattributes benchmarks.

Upstream errors keep their real status code (a prompt that's too long is a
400, not a 502), so SDKs don't retry requests that can't succeed. Errors
on `/v1/messages` use the Anthropic error format.

### Examples

**curl**

```bash
curl http://localhost:8080/v1/chat/completions \
  -H 'content-type: application/json' \
  -d '{"model": "Qwen3-8B-Q4_K_M",
       "messages": [{"role": "user", "content": "Hello!"}]}'
```

**OpenAI Python SDK**

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8080/v1", api_key="none")
reply = client.chat.completions.create(
    model="Qwen3-8B-Q4_K_M",
    messages=[{"role": "user", "content": "Hello!"}],
)
print(reply.choices[0].message.content)
```

**Claude Code, Codex and other coding agents**

```bash
neuraldeck launch claude                    # Claude Code on the model being served
neuraldeck launch claude -m coder           # ... on a model, alias or router you name
neuraldeck launch codex -m Qwen4-35B        # Codex CLI
neuraldeck launch claude -- -p "explain this repo"   # after --: the agent's own arguments
eval "$(neuraldeck launch env)"             # just the settings, for any other tool
```

`neuraldeck launch` starts the agent with the proxy's address, a proxy
token, the model and the model's context size already set, so there is
nothing to export by hand. It runs on the machine NeuralDeck runs on.

* The token is one of its own, named `neuraldeck launch`, made the
  first time: it appears under Settings → Proxy Auth Tokens and in the
  [Usage](#usage) tally, and revoking it there cuts the agents off.
* **claude** gets `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN`, the
  model under every name Claude Code asks for (`--small-model` sets a
  different one for its background requests), the context size, and
  `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1` so update checks and
  telemetry do not go out. Your Claude settings files are not changed.
* **codex** gets a profile of its own, `neuraldeck.config.toml` beside
  your Codex `config.toml` (which is left alone), and is started with
  `-p neuraldeck`. It talks to `/v1/responses`.
* **env** prints `OPENAI_BASE_URL`, `OPENAI_API_KEY`,
  `ANTHROPIC_BASE_URL`, `ANTHROPIC_AUTH_TOKEN` and `OLLAMA_HOST` as
  `export` lines. `--print-env` does the same for an agent without
  starting it. Both print the token.

By hand, for Claude Code or any Anthropic client:

```bash
export ANTHROPIC_BASE_URL=http://localhost:8080
export ANTHROPIC_AUTH_TOKEN=none        # or a proxy token, once you have made one
export ANTHROPIC_MODEL=OrcaSAQ-2-27B                  # a served model name
export ANTHROPIC_DEFAULT_HAIKU_MODEL=OrcaSAQ-2-27B    # background tasks too
claude
```

Claude Code also sends background requests under a small-model name.
Point those at a served model as well, or strict routing answers them with
a 404.

**Images, audio and video** go in chat messages as usual: `image_url`
parts for images, `input_audio` parts for speech (transcribed by
whisper-server and replaced with the text), and `video_url` parts for
video (sampled into frames for vision models; needs `ffmpeg`). Long videos
are sampled evenly across the whole clip, up to `max_frames` frames.

## How-to recipes

**Keep everything on this machine.** Set **Dashboard bind address**,
**Proxy bind address** and **llama bind address** to `127.0.0.1` in
Settings. The proxy restarts itself; the dashboard offers a restart button.

**A/B a fork against upstream.** Add both builds under llama-server
builds, launch the model on one, run the standard bench a few times,
**Relaunch** it on the other (pick the backend first), and bench again.
The Benchmarks chart puts the two side by side.

**Run two models at once.** Launch one, then another. Each gets its own
port and the proxy routes by name. NeuralDeck refuses a launch that won't
fit in free VRAM. Tick **replace running instances** to swap instead.

**Speed up decoding with MTP.** Download a model with its MTP head (the
downloader ticks it for you), launch it on a backend that supports
`draft-mtp` with spec **auto**, and compare against spec **off** on the
Benchmarks tab. The Prompt Lab shows draft acceptance.

**Use speculation without a draft model.** Set spec to **ngram**. It
drafts from text already in the context, which helps most on code and
repetitive output.

**Change ports.** Change **Proxy port** (the proxy restarts on the new
port) or **Dashboard port** (use the restart button; the page follows you
to the new port). Ports must not collide with each other or fall inside
the llama port range.

**Add speech input.** Build whisper.cpp, set **whisper-server binary** and
**Whisper model** in Settings, and start whisper-server from the Servers
panel. `input_audio` parts in chat requests are then transcribed.

**Give the chat free web search with SearXNG.** One container, no account,
no key. Make a settings file that allows JSON output, then run it on
localhost:

```bash
mkdir -p ~/.local/share/neuraldeck/searxng
cat > ~/.local/share/neuraldeck/searxng/settings.yml <<YML
use_default_settings: true
general:
  instance_name: "NeuralDeck search"
search:
  formats: [html, json]
server:
  secret_key: "$(openssl rand -hex 32)"
  limiter: false
  image_proxy: false
YML
docker run -d --name searxng --restart unless-stopped -p 127.0.0.1:8888:8080 \
  -v ~/.local/share/neuraldeck/searxng:/etc/searxng \
  -e BASE_URL=http://127.0.0.1:8888/ searxng/searxng:latest
```

Then put `http://127.0.0.1:8888` in **Settings → Chat Tools → SearXNG
URL**. `web_search` appears in the chat's tool list at once. The
container comes back after a reboot; `docker logs searxng` if it does
not answer.

**Reset the panel layout.** Press **Reset layout** in the header.

## Settings reference

Every setting is on the **Settings** tab. Each can also be set in
`config.json` (same key) or with an environment variable
`NEURALDECK_<KEY>` in upper case (e.g. `NEURALDECK_DECK_PORT`). Precedence
is environment, then `config.json`, then the default.

The **Applies** column says when a change takes effect:

* **now**: the dashboard re-reads settings on save (launch settings apply
  to the next launch, service commands to the next start);
* **proxy**: read by the proxy; saving restarts the proxy for you;
* **restart**: captured when the dashboard started; the page offers a
  restart button.

### Models

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `model_dirs` | `~/models` (and `/mnt/models` on Linux) | now | Folders scanned for models. A folder that isn't mounted right now is kept and flagged |
| `download_dir` | the first model directory | now | Where the Hugging Face downloader puts new models |

### Backends

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `backends` | the first `llama-server` found | now | Label → path to a `llama-server` binary or a `vllm` executable |
| `default_backend` | the first backend | now | Which backend the launch form starts on |
| `llama_port_range` | `8081-8089` | proxy | Ports models are launched into and the proxy discovers (at most 64). Running instances keep their ports |
| `llama_host` | `0.0.0.0` | now | What launched servers bind to. `127.0.0.1` keeps them off the network |

### Launch defaults

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `ctx` | `32768` | now | Context size (1,024–1,048,576). llama.cpp splits it across slots |
| `slots` | `1` | now | Parallel requests (1–64) |
| `spec` | `auto` | now | `auto` (MTP head when present), `ngram`, or `off` |
| `thinking` | `off` | now | `off`, `low`, `medium`, `high` |
| `kv_cache_type` | `q8_0` | now | llama.cpp `-ctk`/`-ctv`, e.g. `f16`, `q8_0`, `q4_0` (forks may add more) |
| `flash_attn` | `on` | now | `on`, `off`, `auto`; passed as `-fa` on builds that take a value |
| `n_gpu_layers` | `999` | now | `-ngl`. 999 offloads everything that fits |
| `threads` | `0` | now | CPU threads; 0 uses the physical core count |
| `extra_llama_args` | none | now | Appended to every llama-server launch, one argument per entry |

### vLLM

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `vllm_kv_cache_dtype` | `auto` | now | `--kv-cache-dtype`: `auto`, `fp8`, `fp8_e4m3`, `fp8_e5m2`. fp8 halves KV memory at a small quality cost |
| `vllm_gpu_frac_max` | `0.92` | now | Ceiling for `--gpu-memory-utilization` (0.5–0.98). Each launch is sized to the VRAM actually free, never above this |
| `vllm_extra_args` | none | now | Appended to every `vllm serve`, one argument per entry |

### Sampling

Launch-time defaults; a request can always override them.

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `temp` | `0.7` | now | Temperature (0–5) |
| `top_p` | `0.95` | now | Top-p (0–1) |
| `min_p` | `0.05` | now | Min-p (0–1) |
| `repeat_penalty` | `1.05` | now | Repeat penalty (0–5) |

### Chat tools

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `tools_enabled` | `true` | at once | The master switch for tool calling from the Chat tab (see [Chat tools](#chat-tools)) |
| `search_provider` | `auto` | at once | `brave`, `searxng`, or `auto` (Brave when a key is set, else SearXNG when a URL is set) |
| `brave_api_key` | — | at once | A Brave Search API key; a config file holding one is made mode 0600 |
| `searxng_url` | — | at once | A SearXNG instance with the json format enabled |
| `github_token` | — | at once | Optional; raises `read_github`'s rate limit from 60 to 5,000 an hour |
| `comfy_workflow` | — | at once | A ComfyUI API-format workflow with `{prompt}` etc.; enables `generate_image` |
| `sandbox_installs` | `true` | at once | Whether the chat may pip/npm-install into the sandbox (`install_packages`) |
| `browser_sessions` | `true` | at once | The per-account Playwright MCP browser (needs Docker; the image, about 1 GB, is fetched on first use) |
| `context7_enabled`, `context7_api_key` | `true`, — | at once | Context7's documentation tools, and an optional key for a higher rate limit |
| `git_push` | `false` | at once | Whether the chat's `git` tool may push, with the GitHub token for github.com |

### Image generation

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `sd_bin` | `~/stable-diffusion.cpp/build/bin/sd-server` | next start | stable-diffusion.cpp's server; the Servers panel shows it when the file exists |
| `sd_diffusion_model`, `sd_text_encoder`, `sd_vae` | — | next start | the model's files (Z-Image: the GGUF, `qwen_3_4b.safetensors`, `ae.safetensors`) |
| `sd_port` | `7860` | proxy | where sd-server listens (on 127.0.0.1; the proxy relays) |
| `sd_steps`, `sd_cfg_scale` | `8`, `1.0` | next start | generation defaults a request can override |
| `sd_extra_args` | — | next start | appended to the command, e.g. `--offload-to-cpu` |
| `sd_edit_model` | `false` | at once | the loaded model is an instruction-editing model (FLUX.2 Klein, Qwen Image Edit, Kontext): a picture from the chat is sent as a reference to edit rather than an img2img start |

### Music

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `music_bin` | `acemusic` on `PATH`, else `~/ACE-Music-V1-Flash/target/release/acemusic` | next start | ACE Music's program; with a models folder the Music tab can use it |
| `music_models` | — | next start | the folder holding `lm/`, `dit/` and `decoder/` |
| `music_python` | the checkout's `.venv` python | next start | the inference environment (`ACEMUSIC_PYTHON`) |
| `music_out` | `<data dir>/music` | next start | songs and the music library |
| `music_port` | `23765` | next start | where the service listens, on 127.0.0.1 |
| `music_vram_gib` | `0` | next start | GPU memory acemusic plans for (`ACEMUSIC_SIMULATE_VRAM_GIB`); 0 reads the card |
| `music_lyrics_model` | — | at once | the chat model that writes titles, styles and lyrics; empty: the first serving |
| `music_desuno` | `~/DeSuno` when it is there | at once | a DeSuno checkout: the AI-music verdict and stem inspection for song analysis |
| `music_analysis_python` | the DeSuno folder's `.venv` python, else the music python | at once | the python that analyses songs (numpy, scipy; demucs for stems) |
| `music_extra_args` | — | next start | appended to `acemusic serve`, e.g. `--lm-backend nanovllm` |

### Abliteration

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `heretic_bin` | `~/heretic/.venv/bin/heretic` when it is there, else `heretic` on `PATH` | at once | the Heretic program the Abliteration tab runs |
| `abliterate_out` | the download directory | at once | where the models the tab makes are saved |

### Tool integrations

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `ha_url`, `ha_token` | — | at once | A Home Assistant instance and a long-lived token; enable `home_assistant` |
| `music_assistant_url`, `music_assistant_token` | —, — | at once | A Music Assistant server and a long-lived token from its Settings → Profile; enable the `music_*` tools |
| `paperless_url`, `paperless_token` | —, — | at once | A Paperless-ngx archive, and an optional token shared by accounts that have not saved their own |
| `claude_bin` | `claude` on `PATH`, else `~/.local/bin/claude` | at once | The Claude Code program the `claude_code` chat tool runs |
| `claude_code_account` | — | at once | The dashboard account that uses this machine's own Claude Code sign-in (`~/.claude`); every other account signs in for itself |
| `notes_dir` | `notes/` in the data directory | at once | Where each account's notes vault lives, in a folder named after the account |
| `maps_geocoder_url`, `maps_router_url` | —, — | at once | Your own Nominatim and OSRM servers for `directions` and `find_places`; empty uses the public OpenStreetMap ones |
| `smtp_host`, `smtp_port`, `smtp_user`, `smtp_password`, `smtp_from` | —, `587`, —, —, — | at once | The mail server for `send_email`; STARTTLS when offered, implicit TLS on 465 |
| `google_client_id`, `google_client_secret`, `google_redirect_uri` | —, —, — | at once | The deck's Google OAuth client, which lets each account connect its own Google (see **Google** under Chat tools) |

### Ports

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `deck_port` | `8770` | restart | The dashboard's port |
| `deck_auth` | `true` | now | Require signing in to the dashboard (see [Signing in and accounts](#signing-in-and-accounts)). Off: anyone who can reach the port is an admin |
| `deck_host` | `0.0.0.0` | restart | The dashboard's bind address. `127.0.0.1` keeps it on this machine |
| `proxy_port` | `8080` | proxy | The port clients point at |
| `proxy_host` | `0.0.0.0` | proxy | The proxy's bind address |

### Speech & video

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `whisper_bin` | `whisper-server` on `PATH`, else `~/whisper.cpp/build/bin/whisper-server` | now | whisper.cpp's server, for speech input |
| `whisper_model` | `~/whisper.cpp/models/ggml-large-v3-turbo.bin` | now | A `ggml-*.bin` model |
| `whisper_port` | `8090` | proxy | Where whisper-server listens |
| `ffmpeg` | from `PATH` | proxy | Needed only for video input |
| `video_fps` | `1.0` | proxy | Frames per second sampled from video (0.1–30), lowered for long clips so frames cover the whole video |
| `max_frames` | `30` | proxy | Frames per video (1–500) |
| `tts_endpoint` | `http://127.0.0.1:<tts_port>` | proxy | An OpenAI-compatible `/v1/audio/speech` server |
| `tts_default_voice` | none | proxy | Voice used when a client doesn't name one |

### Proxy

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `strict_model_routing` | `true` | proxy | A request naming a model nothing serves is an error (on), or goes to the default instance (off) |
| `llama_timeout` | `600` | proxy | Seconds to wait on a model server (1–7200) |
| `whisper_timeout` | `300` | proxy | Seconds to wait on whisper-server (1–7200) |

### Importing and exporting settings

**Export Config** in the Settings page's save bar downloads `config.json`
as stored (with a small `_neuraldeck` header naming the version and
time), so it imports back exactly. **Import Config** takes such a file,
shows what it holds, and offers two modes:

* **Merge** applies the file's settings and leaves everything else as it
  is.
* **Replace** makes the file the whole configuration: settings it does
  not mention return to their defaults.

Known settings are validated as if saved from the page; keys the page
does not know (the [settings not on the page](#settings-not-on-the-page))
are written as-is. Settings fixed in the environment are left alone, and
a setting the proxy reads restarts it, like a save. Accounts, sessions,
proxy tokens and the benchmark history are not part of the config and are
untouched.

### Remote servers

Also a panel of its own on the Settings page: other OpenAI-compatible
servers the proxy sends requests to. A second inference box, another
NeuralDeck, llama-server, vLLM, Ollama, LM Studio or a hosted API is
listed by a name, its address (`http://gpu-box.lan:8080`; a trailing `/v1`
is fine) and, when it wants one, an API key.

* **Test** asks the address what it serves before anything is saved;
  **Add Server** saves it. Each row shows whether the server answers and
  the models it lists; **Check** asks again, **Turn Off** keeps the entry
  but stops routing to it.
* The server's models join the ones launched on this machine in
  `/v1/models`, in Lumen's model picker (with the server's name beside
  them) and in Prompt Lab. A request goes to whichever server has the
  model it names, on every route: `/v1/chat/completions`,
  `/v1/messages`, `/v1/embeddings`, `/v1/completions`, `/v1/responses`.
* The dashboard's Servers panel lists each remote server after the
  local ones, marked REMOTE with the models it serves, or NOT ANSWERING
  with the reason.
* When this machine serves a model of the same name, this machine
  answers. `server-name/model` (say `gpu-box/qwen4-32b`) asks the remote
  one. A request that names no model stays here while anything is
  running here.
* The caller's own credentials never leave: the proxy token, cookies and
  forwarding headers are stripped, and each server is sent only the key
  listed for it.
* A server that is switched off is asked again every 30 seconds and its
  models come back by themselves; it does not slow requests for models
  on this machine. Benchmarks, launch settings and the dashboard's
  gauges stay about this machine.
* The list is `remote_servers.json` in the data directory, readable only
  by your user because it holds the keys; it is not part of a config
  export. The proxy re-reads it when it changes, so nothing restarts.
  Only an administrator sees or changes it.

### Usage

A Settings panel with how many tokens went through the proxy: prompt
tokens read and tokens generated, per caller and per model, for today,
the last 7 or 30 days, or the last 12 months. Only an administrator
sees it.

* A **caller** is a proxy token (by its name), an account's own token,
  or an account using the dashboard (Lumen, Prompt Lab), shown as
  `name (dashboard)`. The dashboard's own work (chat titles, scheduled
  tasks) is `dashboard`; while the proxy takes requests without a
  token, everything is `no token`.
* The figures are the ones the model server reports with each answer:
  the `usage` block, or llama-server's `timings` at the end of a
  stream. Cached prompt tokens count as read. A request that failed
  before any answer is not counted. A model on a remote server is
  listed as `server-name/model`.
* Chat, Messages, completions, Responses, embeddings and reranking are
  counted; speech, transcription and images are not.
* Only counts are kept, never a prompt or an answer: `usage.json` in
  the data directory holds one total per day, caller and model, for
  the last 400 days.
* `GET /neuraldeck/metrics` on the proxy gives the same counters since
  the proxy started in Prometheus format (`neuraldeck_requests_total`,
  `neuraldeck_prompt_tokens_total`,
  `neuraldeck_completion_tokens_total`, labelled `caller` and
  `model`). It needs a proxy token like everything else; `/metrics`
  is still the model server's own.

### Routing

A Settings panel for names the proxy answers to that are not models
themselves. Only an administrator sees it. The setup is `routing.json`
in the data directory; the proxy re-reads it when it changes, so
nothing restarts.

**Aliases.** A stable name for whichever model should answer it.
Clients keep sending `coder`, and you change what is behind it here.
An alias may list several models: they are tried in order and the
first one being served answers, so the later ones are standbys (a
model on this machine first, the same on another box second, say).
Write a model on a remote server as `server-name/model`. Aliases are
listed in `/v1/models` with `"owned_by": "neuraldeck"`, and work on
every endpoint that routes by model, the Anthropic one included, which
makes them the way to give a client that insists on its own model
names (`claude-haiku-4-5`, `gpt-4o`) a local model.

**Routers.** A name that picks the model per request, from what the
request contains. Clients send the router's name (say `auto`) as the
model. Its rules are read top to bottom and the first one that holds
decides; when none does, the router's default model answers. A rule or
the default may name an alias, so a router can have standbys too.

| A rule can ask whether | In `routing.json` |
|---|---|
| the request has an image (or not) | `"has_images": true` |
| the request offers tools (or not) | `"has_tools": true` |
| the last message is at least / at most N characters | `"min_chars"`, `"max_chars"` |
| everything sent is at least / at most N characters | `"min_total_chars"`, `"max_total_chars"` |
| the conversation has at least / at most N turns | `"min_turns"`, `"max_turns"` |
| the last message mentions any of some words | `"keywords": ["poem", "story"]` |

A turn is a message from the person, not a tool result sent back. The
page edits one condition per rule; in `routing.json` a rule's `when`
may hold several, and all of them must hold. **Test** under the list
says which model a prompt would go to, and by which rule, without
sending it; the proxy log says the same for real requests (`[route]
router 'auto' -> … (rule 2)`). Routers read chat, Messages, Responses
and completion bodies, so they also work for Claude Code and other
Anthropic clients.

**Load on request.** Off until you switch it on. With it on, a request
naming a model that is on this machine but not running starts that
model, with the launch settings saved for it (or the recommended ones
if it was never launched), and is answered once the model is ready
instead of getting a 404. The first request waits for the load; later
ones do not.

* With it on, `/v1/models` and Ollama's `/api/tags` also list the
  models on disk that are stopped, marked `"status": {"value":
  "unloaded"}`, so an app that picks from a list can choose one and
  have it loaded. **Show stopped models in the model list** (on by
  default) turns that off, leaving only what is running; `/api/ps`
  always shows only what is running. Lumen's model picker shows them
  too, marked **On demand**: pick one and it loads when you send the
  first message. Each row of the picker gives the model's size on disk
  and what it can do (vision, reasoning, tools): asked of a running
  model, read from the files of a stopped one.
* It applies to requests that do work: chat, Messages, completions,
  Responses, embeddings and reranking. A status question (`/props`,
  `/slots`, `/tokenize`, `/v1/models`) never starts anything, and
  neither does a name that matches no model on disk.
* If the model does not fit beside what is running, the model that was
  asked for least recently is stopped first, then the next, until it
  fits. Never stopped: a **pinned** model, an embedding server, a
  server outside the dashboard's port range, and a model in the middle
  of an answer. If stopping all the others still would not make room,
  nothing is stopped and the request gets a 503 saying so.
* Whether a model fits is judged against free VRAM. On a machine whose
  GPU shares system memory (an APU serving models from GTT), it is
  also judged against the RAM that is really available, less 4 GiB:
  the GPU's pool can look free while other programs hold the RAM
  behind it, and filling it then runs the whole machine out of memory.
  The same check applies to launches from the dashboard.
* One load at a time. A request for a model that is already loading
  waits for it; the wait is capped (600 seconds by default), after
  which the request gets a 504 while the model keeps loading.
* An alias loads too: when none of its models is serving, the first
  one that can be loaded is.
* The panel lists what was loaded and stopped, and the proxy log has a
  `[route] loaded …` line per load.

The proxy asks the dashboard to do the launching, over
`/api/internal/load` with the key in `proxy_internal.key`, so both
must be running.

**Let MCP clients load and stop models.** Off until you tick it. The
proxy's [MCP server](#mcp-server) always offers listing, asking and
usage; with this on it also offers `load_model` and `unload_model`,
with the same protections as above. It is separate from load on
request: either can be on without the other.

### Fans

A Settings panel for the machine's own fans and power mode, on the
mini PCs built around the Sixunited AXB35-02 board (Corsair AI
Workstation 300, GMKtec EVO-X2, Bosgame M5, FEVM FA-EX9, Peladn YO1,
NIMO AI MiniPC). On any other machine the panel does not appear.

These boards run their fans from an embedded controller that Linux
cannot reach by itself. The community driver
[ec-su_axb35-linux](https://github.com/cmetz/ec-su_axb35-linux) opens
it, and one script installs that driver and lets your user set the
fans:

```bash
sudo scripts/install-fan-driver.sh            # install or update
sudo scripts/install-fan-driver.sh --remove   # take it out again
```

It builds the module through DKMS (so it survives kernel updates),
loads it at boot, and adds a udev rule giving your group write access
to the control files. It is a third-party kernel module, pinned to one
commit; read the script before running it. With Secure Boot on, the
module has to be signed and the script stops and says so.

Each of the three fans (two on the processor, one for the case) is on
one of:

* **Automatic**: the board decides, as it does without the driver.
* **Fixed**: one speed, in steps of 20%. A processor fan cannot be
  held at 0%.
* **Curve**: five temperatures at which the fan steps up to 20, 40,
  60, 80 and 100%, and five at which it steps back down. No step may
  wait past 97 °C, the stock curve's last one.

The power mode (Quiet, Balanced, Performance) is how much power the
processor may draw, which decides how much heat there is to move.
The driver forgets curves on reboot, so the setup is kept in
`fans.json` and applied again when the dashboard starts. **Reset All
to Automatic** hands every fan back to the board and deletes that
file. Only an administrator sees the panel.

### Proxy auth tokens

Not a config.json setting but a panel of its own at the top of the
Settings page. The proxy accepts any request until the first token is
generated; from then on every request (except `GET /health` and the web
UI's page) must send one, as `Authorization: Bearer <token>` or as
`x-api-key`. Requests without a valid token get a 401 in the client's own
error shape (OpenAI or Anthropic).

* **Generate Token** makes one under the name you give it (what will use
  it: a laptop, Claude Code, a script). The token appears with a Copy
  button.
* The table shows each token's name, its first characters, when it was
  made and when it was last used. The eye beside a token reveals the whole
  of it and the copy icon copies it; **Regenerate** gives it a new secret,
  so whatever used the old one stops at once and the name and history
  stay; **Revoke** deletes it, and whatever used it fails on its next
  request.
* Tokens are kept in `proxy_tokens.json` in the data directory, readable
  only by your user: the SHA-256 the proxy checks against and, so Show can
  work, the token itself. Anyone who can read that file can use the
  proxy, which was already true of the dashboard's own key beside it.
  Tokens made by an older NeuralDeck have no stored secret, so their eye
  and copy icons are greyed out ("regenerate to show") until they are
  regenerated once.
* Revoking the last token makes the proxy open again.
* **Tokens issued at sign-in.** An app that signs in with a deck account
  never needs a token pasted into it: it adds `"token": true` to
  `POST /api/login` (`{"name", "password", "token": true}`) and the reply
  carries `proxy_token`, a token of the account's own, named
  "Lumen (*name*)" and tagged *at sign-in* in the table. It is made on the
  first such sign-in and the same one comes back on every sign-in after,
  on any device. An app already signed in gets it from `POST /api/me/token`
  (`{"rotate": true}` gives it a new secret) and gives it up with
  `DELETE /api/me/token`. Deleting the account, an admin password reset or
  taking away its Lumen access revokes it. Accounts without Lumen access
  get none, and while the proxy is open the reply says `"proxy_open": true`
  with no token, since making the first token would close the proxy to
  every other client.
* **Hugging Face tokens for apps.** Each account can keep its own Hugging
  Face token (account menu → Account → Hugging Face Token), checked with
  Hugging Face when saved. It is handed to that account's apps, so Lumen on
  the phone can download models to run on the device, gated ones included:
  `POST /api/login` with `"token": true` returns it as `hf_token` (or null),
  and `GET /api/me/hf-token` returns `{"hf_token", "set", "hint",
  "hf_user", "saved"}`. `PUT /api/me/hf-token` with `{"hf_token": "hf_..."}`
  saves one (400 if Hugging Face refuses it; saved unchecked when Hugging
  Face cannot be reached) and `DELETE` forgets it. Tokens are kept in
  `hf_tokens.json` in the data directory (mode 0600), apart from the
  accounts file, and no account, admins included, can read another's
  through the dashboard. Deleting an account deletes its token. This is
  separate from the token the dashboard itself uses to download models.
* Changes take effect at once: the proxy re-reads the file when it changes.
* The Chat tab and Prompt Lab keep working without a token. They reach the
  proxy through the dashboard, which signs its own requests with a key the
  two processes share (`proxy_internal.key`, readable only by your user).
  Anyone who can open the dashboard can therefore use the models, which
  was already so: the dashboard itself has no authentication.

Running instances started with llama-server's `--api-key` are unaffected:
the proxy still passes the client's `Authorization` header through to
them.

### Dashboard

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `peak_bw_gbs` | `89.6` | now | Memory bandwidth in GB/s for the roofline panel. **Set it for your hardware** (e.g. about 1008 for an RTX 3090 Ti, 936 for an RTX 3090, 256 for a Strix Halo APU) |
| `vram_total_gb` | `0` | now | VRAM total, only used when no driver reports one. 0 leaves it unknown |
| `history_len` | `600` | restart | Points kept in the charts (60–86,400) |
| `sample_interval` | `1.0` | now | Seconds between telemetry samples (0.2–60) |

### Optional services

| Key | Default | Applies | Meaning |
| --- | --- | --- | --- |
| `tts_cmd` | none | now | Command that starts a TTS server, one argument per entry. Empty means Kokoro in Docker (below), or no service without Docker |
| `tts_port` | `8004` | proxy | Where the dashboard looks for the TTS server (Kokoro's container is published here) |
| `tts_kokoro` | `true` | now | With no `tts_cmd` and Docker installed, offer Kokoro as the TTS server. The first start pulls the image |
| `tts_kokoro_image` | `ghcr.io/remsky/kokoro-fastapi-cpu:latest` | now | The Kokoro image; `kokoro-fastapi-gpu` for an NVIDIA box |
| `comfy_cmd` | none | now | Command that starts ComfyUI. Empty hides the service |
| `comfy_port` | `8188` | now | ComfyUI's port |

### Validation and safety

* Values that would stop NeuralDeck from starting are **refused before the
  file is written**: host names with a scheme or port, ports out of range
  or colliding with each other or the llama port range, a range of more
  than 64 ports, non-finite or fractional numbers.
* A `config.json` that isn't valid JSON (a hand edit gone wrong) is
  **never silently replaced**: the page shows the error and refuses to save
  until the file is fixed or removed. `neuraldeck doctor` reports it too.
* A setting fixed by an environment variable shows an **env** badge and is
  read-only on the page.
* **Clearing a field means "use the default"**, not "set it to empty". The
  *use default* button next to a stored value does the same.
* Unsaved edits survive switching views; the page warns before you leave
  with unsaved changes.

## Configuring without the page

`config.json` lives in the data directory (see
[Where things are stored](#where-things-are-stored)) and uses the same keys
with JSON types:

```json
{
  "backends": {
    "llama.cpp": "/home/me/llama.cpp/build/bin/llama-server",
    "fork":      "/home/me/my-fork/build/bin/llama-server",
    "vLLM":      "/home/me/vllm-env/bin/vllm"
  },
  "default_backend": "llama.cpp",
  "model_dirs": ["/home/me/models", "/mnt/big/models"],
  "peak_bw_gbs": 1008,
  "ctx": 65536
}
```

The same with environment variables:

```bash
export NEURALDECK_BACKENDS="llama.cpp=/home/me/llama.cpp/build/bin/llama-server"
export NEURALDECK_MODEL_DIRS="/home/me/models:/mnt/big/models"   # ';' on Windows
export NEURALDECK_PEAK_BW_GBS=1008
export NEURALDECK_TTS_CMD="python -m my_tts --port 8004"        # split like a shell would
```

* Path lists (`model_dirs`) are joined with the OS path separator (`:` on
  Linux/macOS, `;` on Windows).
* Commands (`tts_cmd`, `comfy_cmd`, `extra_llama_args`, `vllm_extra_args`)
  are split like a shell command line.
* `~` is expanded in paths. An empty variable counts as unset.

### Settings not on the page

These are rarely needed and can only be set in `config.json` or the
environment:

| Key | Default | Meaning |
| --- | --- | --- |
| `home` (env `NEURALDECK_HOME` only) | platform data directory | Moves the data directory itself, including `config.json` |
| `log_dir` | `<data dir>/logs` | Where model and service logs go |
| `bench_file` | `<data dir>/bench.jsonl` | Benchmark history |
| `proxy_log`, `whisper_log`, `tts_log`, `comfy_log` | in `log_dir` | Individual service logs |
| `llama_bin` | auto-detected | The `llama-server` used when `backends` isn't set |
| `max_upload_mb` | `512` | The proxy's request size limit, in MB (larger requests get a 413) |
| `tts_default_model` | `tts-1` | Model name sent to the TTS backend when a client doesn't give one |

## Command line

| Command | What it does |
| --- | --- |
| `neuraldeck` | same as `neuraldeck up` |
| `neuraldeck up` | starts the proxy (in the background, if it isn't running) and the dashboard (in the foreground) |
| `neuraldeck up --open` | the same, and opens the dashboard in a browser once it answers |
| `neuraldeck up --no-proxy` | dashboard only; leaves the proxy alone |
| `neuraldeck up --stop-proxy` | also stops the proxy when the dashboard exits |
| `neuraldeck deck [--open]` | dashboard only |
| `neuraldeck proxy` | the proxy only, in the foreground |
| `neuraldeck --version` | the [version](#version) that is installed |
| `neuraldeck doctor` | resolved config, detected hardware, backends (with their kind and version), models, and what's running |
| `neuraldeck launch claude\|codex [-m MODEL] [-- ARGS]` | starts a coding agent against the proxy with its address, token and model set (see [Examples](#examples)) |
| `neuraldeck launch env` | prints those settings as `export` lines for any other tool |

Run `neuraldeck doctor` first on a new machine: it tells you what was
found and what's missing before anything tries to start.

**Stopping:** press **Ctrl+C** in the terminal running the dashboard. The
proxy keeps running in the background unless you started with
`--stop-proxy`; stop it from the Servers panel. Model servers keep running
until you stop them.

## Where things are stored

The **data directory** is `~/.local/share/neuraldeck` on Linux/macOS
(`$XDG_DATA_HOME/neuraldeck` if set) and `%LOCALAPPDATA%\NeuralDeck` on
Windows, or wherever `NEURALDECK_HOME` points. The Settings tab and
`neuraldeck doctor` print the exact paths.

```
neuraldeck/
├── config.json            ← your settings
├── users.json             ← dashboard accounts (scrypt hashes); mode 0600
├── sessions.json          ← dashboard sign-in sessions; mode 0600
├── admin-initial-password.txt ← the first admin password, until it is changed
├── proxy_tokens.json      ← proxy auth tokens (hash and secret); mode 0600
├── proxy_internal.key     ← the dashboard's own key for the proxy; mode 0600
├── footprints.json        ← what each model really took in memory the last time it loaded, used by the check before a launch
├── provider_keys.json     ← each account's own OpenAI, Claude and Gemini API keys; mode 0600
├── claude-code/           ← per-account Claude Code sign-in folders (Claude Code's own files) and empty work folders
├── remote_servers.json    ← other OpenAI-compatible servers the proxy routes to, with their keys; mode 0600
├── usage.json             ← tokens through the proxy per day, caller and model (counts only)
├── routing.json           ← aliases and other routing set in Settings → Routing
├── fans.json              ← fan modes, curves and power mode, applied again at start (AXB35-02 boards)
├── chats/<account>/       ← each account's saved chats, one JSON file per chat; mode 0600
├── documents/<account>/   ← files the chat's document tools can read (and documents/_shared/)
├── generated/<account>/   ← images, clips and files the chat's tools made
├── workspace/<account>/   ← code projects (one folder each), .pkgs/ (pip installs), .sql/ (scratch databases)
├── tasks/<account>.json   ← scheduled prompts
├── bench.jsonl            ← benchmark history (newest 5,000 runs)
├── model_updates.json     ← what the last check of downloaded models against Hugging Face found
├── abliterate/            ← the Abliteration tab's jobs: settings, Heretic's log and trial checkpoints
├── bench_baselines.json   ← which row of each model the Benchmarks tab compares the others with
├── last-model.txt         ← the last model launched
├── logs/
│   ├── <model>.log        ← one per model; the previous run is kept as <model>.log.1
│   ├── proxy.log
│   └── whisper.log
└── run/
    ├── proxy.pid          ← pid files for the services NeuralDeck started
    └── vllm-help-*.txt    ← cached `vllm serve --help=all` output
```

## Dashboard API

The dashboard is driven by a JSON API on its own port, which you can
script against too. With sign-in on (the default) a script first posts to
`/api/login` and sends back the `nd_session` cookie it gets; a call behind
a view the account lacks answers 403.

| Method and path | Purpose |
| --- | --- |
| `GET /api/config` | ports, backends (and their kinds), defaults and links for the page |
| `GET /api/version` | `{"version", "commit", "on_disk", "proxy"}`: what the dashboard runs, what is in the checkout now, and what the proxy runs |
| `GET /api/state` | the latest telemetry snapshot plus chart history |
| `GET /api/stream` | server-sent events: one snapshot per sample interval |
| `GET /api/models` | discovered models |
| `POST /api/models/delete` | delete a model's files: `{"name": …}` |
| `POST /api/llama/launch` | launch: `{"model", "backend", "ctx", "slots", "spec", "thinking", "replace", "relaunch"}` |
| `GET /api/launch/status` | progress and log of the current launch |
| `POST /api/llama/{port}/stop` | stop the instance on a port |
| `POST /api/service/{name}/start`, `…/stop` | start or stop `proxy`, `whisper`, `tts`, `comfy`, `sd`, `music` |
| `GET /api/music/status`, `POST /api/music/start` | the music service's state and loaded models; start it |
| `GET /api/music/songs`, `POST /api/music/songs` | the account's songs (`q`, `sort`, `offset`); make one or two (`{"caption", "lyrics", "title", "takes", "ref", "duration", "bpm", "keyscale", "seed"}`) |
| `DELETE /api/music/songs/{id}` | delete a song (stopped first if it is being made); its files go at the music service's next start |
| `POST /api/music/write` | a chat model writes a song: `{"idea", "style", "title", "instrumental", "model"}` → `{"title", "style", "lyrics", "model"}` |
| `GET /api/music/analysis` | what song analysis can do here: `{"ready", "desuno", "stems", "cover", "why"}` |
| `GET /api/music/refs`, `POST /api/music/refs` | the account's reference songs; add one (the file as the body, its name in `X-Name`, or `{"song": id}`) |
| `GET /api/music/refs/{id}`, `DELETE`, `GET …/audio`, `GET …/stems/{part}`, `POST …/analyze` | a reference with its analysis; delete it; its file and stems; analyse again (`{"deep": true}` for stems) |
| `POST /api/music/refs/{id}/score` | the reference's melody and chords as ABC (`{"abc", "bars"}`), transcribed once; `"cover": true` with `"ref"` on `POST /api/music/songs` makes the takes follow it |
| `POST /api/music/refs/{id}/style` | the reference in words: `{"model", "note"}` → `{"style", "title", "theme", "bpm", "key", "duration", "instrumental", "facts"}` |
| `GET /api/music/songs/{id}/analysis`, `POST /api/music/songs/{id}/analyze` | a song's analysis and its likeness to its reference (`?ref=` for another); run it (`{"deep", "ref", "again"}`) |
| `GET /api/music/songs/{id}/stems/{part}`, `POST /api/music/songs/{id}/refine` | a separated part; a style rewritten toward the reference: `{"style", "model"}` → `{"style", "hints", "bpm", "key", "duration"}` |
| `GET /api/music/songs/{id}[/events\|mp3\|flac\|wav\|pcm\|cover]`, `POST /api/music/songs/{id}/pause\|resume\|stop\|retake\|song` | one song: its state, progress events, audio, cover; control it, or rename or rate it |
| `GET /api/logs/{service}?lines=N` | the tail of a log (1–2000 lines) |
| `POST /api/login`, `POST /api/logout`, `GET /api/me`, `POST /api/me/password` | sign in (`{"name", "password"}`; sets the session cookie), sign out, who am I, change my password (`{"current", "new"}`) |
| `GET /api/users`, `POST /api/users`, `DELETE /api/users/{name}`, `POST /api/users/{name}/password`, `POST /api/users/{name}/access` | accounts (admin): list, add (`{"name", "password", "role", "access"}`), delete, reset a password, change role and/or access (`{"role": "admin"\|"user", "access": ["dash", "chat", "prompt", "bench", "music", "abl", "settings"]}`) |
| `GET /api/settings`, `POST /api/settings` | read or save settings |
| `GET /api/settings/export`, `POST /api/settings/import` | download `config.json`; apply one (`{"config": {...}, "replace": bool}`) |
| `GET /api/tokens`, `POST /api/tokens`, `GET /api/tokens/{id}/secret`, `POST /api/tokens/{id}/regenerate`, `DELETE /api/tokens/{id}` | proxy auth tokens: list, generate (`{"name": …}`; the reply carries the `token`), show one, give one a new secret, revoke |
| `GET /api/browse?path=&mode=dir\|file&ext=` | directory listing for the file picker |
| `POST /api/restart` | restart the dashboard |
| `GET /api/me/settings`, `PUT /api/me/settings` | the signed-in account's own Lumen settings and About-me details: `{"saved", "settings"}` (a new account gets its defaults), and save (the body is the settings object) |
| `GET /api/me/providers`, `PUT /api/me/providers/{openai\|anthropic\|gemini}`, `DELETE …` | the account's cloud provider keys: which are saved, each one's last four characters, whether it works and how many models it lists (never a key), plus its Claude Code sign-in state; save one (`{"key"}`, checked with the provider first); remove one |
| `GET /api/me/memory`, `DELETE /api/me/memory/{id}`, `DELETE /api/me/memory` | what the `remember` tool saved for this account (`{"items", "prompt"}`; `prompt` is the block for a system message), forget one, forget all |
| `GET /api/me/connections`, `PUT /api/me/connections/{github\|paperless}`, `DELETE …`, `POST /api/me/browser/reset` | this account's own service tokens (`{"token"}` to save; only whether one is set is ever returned), and closing and wiping its Playwright browser |
| `GET /api/chats`, `PUT /api/chats/{id}`, `DELETE /api/chats/{id}`, `DELETE /api/chats` | the signed-in account's saved chats: list, save one (the body is the conversation), delete one, delete all |
| `GET /api/tools`, `POST /api/tools/run` | the deck's built-in chat tools for this account and whether tool calls are on; run one (`{"name", "args"}`) |
| `GET /api/generated/{file}` | an image or clip a tool made for this account |
| `POST /api/chat` | same-origin relay to the proxy (used by the Chat tab and Prompt Lab); signs with the dashboard's internal key once tokens are required |
| `GET /api/bench`, `POST /api/bench`, `POST /api/bench/delete`, `POST /api/bench/clear` | benchmark history (the `GET` also carries `baselines`) |
| `POST /api/bench/baseline` | mark a model's baseline row: `{"model", "backend", "spec", "power"}`, or `{"model", "clear": true}` |
| `GET /api/hf/search`, `/api/hf/files`, `/api/hf/card` | Hugging Face search, file lists and model-card descriptions (`format=gguf\|hf`) |
| `POST /api/hf/download`, `GET /api/hf/status`, `POST /api/hf/cancel` | the download queue (`"into": <folder>` on a download puts the files back into a model's own folder) |
| `POST /api/hf/updates`, `GET /api/hf/updates` | compare every downloaded model with its repository now; what the last check (this or the daily one) found: `{"checked_at", "daily", "models": [{"name", "repo", "state": "current"\|"update"\|"unknown", "changed", "note"}]}` |
| `GET /api/abliterate`, `POST /api/abliterate/jobs`, `GET /api/abliterate/jobs/{id}`, `POST /api/abliterate/jobs/{id}/stop`, `POST /api/abliterate/jobs/{id}/resume`, `POST /api/abliterate/jobs/{id}/save`, `DELETE /api/abliterate/jobs/{id}` | the Abliteration tab: state, the safetensors models and the jobs; start one (`{"model": <folder or owner/name>, "trials", "quantization": "none"\|"bnb_4bit", "device": "gpu"\|"cpu", "name", "force"}`); one job with its log; stop; resume; save a trial as a model (`{"trial"}`); delete |
| `GET /api/remotes`, `POST /api/remotes`, `PUT /api/remotes/{id}`, `DELETE /api/remotes/{id}`, `POST /api/remotes/test`, `POST /api/remotes/{id}/check` | remote servers (admin): list, add (`{"name", "url", "api_key", "enabled"}`), change, remove, try an address before saving, ask one again for its models |
| `GET /api/routing`, `POST /api/routing/aliases`, `DELETE /api/routing/aliases/{name}`, `POST /api/routing/routers`, `DELETE /api/routing/routers/{name}`, `POST /api/routing/autoload`, `POST /api/routing/test` | routing (admin): everything at once; save or remove an alias or a router; load on request and the MCP switch (`{"enabled", "evict", "timeout", "pinned", "mcp_manage", "list_unloaded"}`); which model a request would go to |
| `GET /api/usage?days=N` | the token tally (admin): totals, per day, per caller and per model |
| `GET /api/fans`, `POST /api/fans/{fan}`, `POST /api/fans/power`, `POST /api/fans/reset` | fans (admin, AXB35-02 boards): state; one fan's mode, level or curves; the power mode; everything back to automatic |
| `POST /api/internal/load`, `POST /api/internal/unload`, `GET /api/internal/models` | for the proxy only, with the key in `proxy_internal.key`: load on request and the MCP tools |

## Troubleshooting

Start with `neuraldeck doctor`. It shows the resolved settings, what was
detected, and any problem with `config.json`.

### Starting and installing

**`could not start llama-server: [Errno 2] No such file or directory: 'llama-server'`**
NeuralDeck didn't find a `llama-server` binary. Add its full path under
**Settings → llama-server builds**. The related warning *could not read
`llama-server --help`* has the same cause.

**Settings I changed don't take effect.**
Check the setting's **Applies** column in the
[reference](#settings-reference). Settings the proxy reads restart the
proxy automatically; dashboard ports and history length need the restart
button. A setting fixed by an environment variable (shown with an **env**
badge) can't be changed from the page.

**The Settings page shows a config error and won't save.**
`config.json` isn't valid JSON, usually after a hand edit. Fix the file (or
remove it to start from defaults) and reload. NeuralDeck never overwrites
a file it can't read, so your other settings aren't lost.

**After updating, a feature is missing or the proxy misbehaves.**
The proxy runs as its own process and keeps the old code until restarted.
Restart the dashboard *and* click **Stop**, then **Start**, on the proxy
in the Servers panel.

**The Windows Start Menu shortcut opens nothing.**
The shortcut runs without a console, so output goes to `deck.log` in the
logs folder. Check it for the error.

**Ctrl+C prints tracebacks or takes several seconds.**
That was fixed; update to the latest version. A clean shutdown now takes
well under a second, even with dashboard tabs open.

### Launching models

**A launch is refused for lack of VRAM.**
Other models are using the memory. Stop one, tick **replace running
instances**, or pick a smaller quant or context. The message says how much
the model needs and how much is free.

**A model with an MTP head launches without speculation.**
The backend doesn't support that head. Gemma 4 assistant heads and some
NextN heads need a fork with `draft-mtp` support; the launch log says
*retrying without speculative decoding* when a head failed to load. The
model still runs normally.

**`unknown model architecture`, `unknown pre-tokenizer type` or `unknown quantization type` in the launch log.**
The build is too old for that model, or the format needs a specific fork
(for example ternary `PTQ1_0`/`PQ2_0` models need the fork that
introduced them). Add a suitable build as another backend.

**`mismatch between text model n_embd and mmproj n_embd`** (or similar).
The mmproj belongs to a different model. Use the mmproj from the same
repo as the model; see [mmproj files](#mmproj-files-which-and-when).

**The launch times out.**
Large models on slow disks can take minutes to load. The launcher waits up
to 10 minutes for llama-server and 20 for vLLM, then stops the process it
started (it never leaves a half-started server behind). Check the model's
log in the Logs panel for the real error.

### Clients and the proxy

**`model 'X' is not being served`.**
The name doesn't match a running model. `GET /v1/models` lists the exact
names. See [How `model` is matched](#how-model-is-matched).

**`model 'X' is ambiguous`.**
More than one running model starts with that name. Send the exact name the
error lists.

**Claude Code shows an error on some requests.**
Claude Code sends background requests under a separate small-model name.
Set `ANTHROPIC_DEFAULT_HAIKU_MODEL` (as well as `ANTHROPIC_MODEL`) to a
served model; see [Examples](#examples).

**A newly launched model isn't found for a few seconds.**
The proxy caches discovery briefly but re-checks on a miss, so this should
resolve itself on the next request. If it persists, the proxy may be an
old version: restart it from the Servers panel.

**Video requests fail.**
`ffmpeg` isn't installed or configured. Install it or set its path under
**Settings → Speech & video**. Everything else keeps working without it.

**A request is rejected with 401 `authentication_error`.**
A proxy token exists, so every request needs one. Send it as
`Authorization: Bearer <token>` (OpenAI clients: `OPENAI_API_KEY`; Claude
Code: `ANTHROPIC_AUTH_TOKEN`) or as `x-api-key`. Lost it? Revoke it and
generate another under **Settings → Proxy Auth Tokens**; revoking every
token makes the proxy open again.

**A request is rejected with 413.**
It's larger than `max_upload_mb` (512 MB by default). Raise it in
`config.json` if you really mean to send that much.

### Models and downloads

**A repo I can see on Hugging Face doesn't appear in the downloader.**
The downloader shows GGUF repos in GGUF mode and safetensors repos in vLLM
mode. A repo in another format (EXL3, AWQ, GPTQ, MLX …) only appears in the
mode that can serve it. EXL3 and similar pre-quantised formats can't be
converted to GGUF; look for a GGUF quant of the same base model instead,
or serve it with vLLM.

**Hugging Face downloads are slow or rate-limited.**
Set an `HF_TOKEN` environment variable (a free read token from your
Hugging Face account) before starting NeuralDeck.

**A downloaded model doesn't show its vision or MTP icon.**
Its mmproj or head isn't in the same folder, or wasn't downloaded. Download
it into the model's folder (or symlink an existing one). The icons come
from the files' headers, so a head that doesn't declare MTP layers isn't
shown as one.

**Deleting a GGUF model left files behind.**
Delete removes only the files belonging to that model. Anything else in its
folder (notes, other quants) is left alone, and the folder is removed only
once it's empty. (A safetensors model's whole folder is removed.)

### vLLM

**`CondaToSNonInteractiveError` when creating the environment.**
Conda wants Anaconda's channel terms accepted. Either accept them
yourself (`conda tos accept …`, as the message says) or create the
environment from conda-forge instead: `conda create -p ~/vllm-env
--override-channels -c conda-forge python=3.12 pip`.

**The first launch takes several minutes.**
Expected: vLLM compiles kernels and captures CUDA graphs on first start.
Later starts reuse the cache.

**flashinfer fails to compile kernels, or complains about PTX versions.**
The `nvcc` in the vLLM environment is newer than PyTorch's CUDA. Pin it:
`~/vllm-env/bin/python -m pip install "nvidia-cuda-nvcc==<torch CUDA>.*"`
(e.g. `13.0.*` for PyTorch built with CUDA 13.0).

**An EXL3 model fails with `quant_method exl3` not supported, or a missing `exllamav3_ext`.**
The EXL3 plugin or the `exllamav3` extension isn't installed, or the wheel
doesn't match PyTorch and CUDA. See [EXL3 models on vLLM](#exl3-models-on-vllm).

**Memory pressure shows *tight* while vLLM runs.**
Expected. vLLM reserves its memory share up front for the KV cache. It
won't grow further, but there's no room for another model beside it.

**vLLM KV cache shows a percentage but no token count.**
Hybrid models (with Mamba-style layers) allocate in large blocks, so a
token count would be misleading; the percentage is vLLM's own figure.

**A vLLM model doesn't appear in the Prompt Lab or Benchmarks.**
Those lists show running models only; launch it first. If requests to it
then fail with *not being served*, restart the proxy: an older proxy
can't discover vLLM servers.

### Telemetry

**The Roofline panel shows over 100%.**
`peak_bw_gbs` is set below your hardware's real memory bandwidth (the
default suits a desktop DDR5 system, not a GPU). Set it in **Settings →
Dashboard**; the panel links there when it detects this.

**GPU readings are blank.**
No supported tool answered: install `nvidia-smi` (NVIDIA driver) or
`amd-smi`/`rocm-smi` (AMD). A tool that fails occasionally is retried with
back-off; one that fails on its very first call is treated as absent until
the dashboard restarts.

**The CPU temperature looks wrong.**
NeuralDeck prefers the CPU package sensor (`coretemp`, `k10temp`,
`zenpower`) over generic ACPI zones, which often report a constant.
If your board exposes only an ACPI zone, that's what's shown.

**KV cache shows — for a llama.cpp model.**
The model hasn't served a request yet, or its log doesn't contain the
lines the dashboard reads. It fills in after the first request.

## Security

The dashboard asks for an account (see [Signing in and
accounts](#signing-in-and-accounts)); an admin can launch processes and
delete model files, so keep admin accounts to people you trust, and change
the generated `admin` password at first sign-in (you are made to). The
proxy is open until you generate a token under **Settings → Proxy Auth
Tokens**, after which it answers only requests that carry one (see [Proxy
auth tokens](#proxy-auth-tokens)). Model servers launched by the deck have
no authentication of their own. By default all three bind to `0.0.0.0` so
other machines on your network can use them.

* Everything is plain HTTP: on a network you do not trust, passwords and
  tokens travel in the clear. Put a TLS-terminating reverse proxy in front
  for anything beyond your own LAN.
* Generate a proxy token before pointing anything beyond this machine at
  port 8080.
* The chat's `fetch_url` tool only fetches public addresses, and a Brave
  key lives in config.json (mode 0600 once set). Turn **Universal Tool
  Calls** off under Settings → Chat Tools if you would rather no model
  reached the network at all.
* On an untrusted network, set `deck_host`, `proxy_host` and `llama_host`
  to `127.0.0.1`.
* Don't expose these ports to the internet. If you need remote access, put
  them behind a VPN or an authenticating reverse proxy.
* Model-publisher plugins (such as vLLM quantisation plugins) run inside
  the server process. Review them before installing, and pin the version
  you reviewed.

### Exposing both over one ngrok URL

The dashboard relays every path that isn't its own to the proxy, so one
ngrok endpoint pointed at the dashboard serves both. In `ngrok.yml` (agent
config version 3), with a domain reserved for this machine:

```yaml
endpoints:
  - name: neuraldeck
    url: https://YOUR-DOMAIN.ngrok.app
    upstream:
      url: 80
```

Then `ngrok config check` and `ngrok start --all`. The dashboard answers
`/`, `/login`, `/static/…` and `/api/…`; every other path (`/v1/…`,
`/health`, `/props`) goes on to the proxy untouched, streaming included.
Clients use `https://YOUR-DOMAIN.ngrok.app/v1` with a proxy token as their
API key, and people sign in to the page at the root. The proxy checks its
own tokens and the relay adds none, so generate a proxy token first: the
proxy is open until one exists. The llama.cpp web UI at the proxy's own
root is not reachable this way; the Chat tab covers it.

A folder the downloader filled also holds `.neuraldeck-source.json`,
naming the Hugging Face repository it came from, for the
[update check](#checking-downloaded-models-for-updates).

## Uninstall

If you installed with `install-ubuntu.sh`, `./install-ubuntu.sh
--uninstall` stops and removes the two services, the `neuraldeck` command
and the virtual environment, and keeps your data; add `--purge` to delete
the data directory too. The checkout folder is yours to delete after.

Otherwise, stop NeuralDeck, then delete:

* the checkout folder, which holds the default `venv`;
* the virtual environment you chose with `--dir` / `-Dir`, if you did;
* `~/.local/bin/neuraldeck`, the launcher `install.sh` writes (Linux/macOS);
* the Start Menu shortcut `NeuralDeck.lnk` in
  `%APPDATA%\Microsoft\Windows\Start Menu\Programs` (Windows);
* the data directory (`~/.local/share/neuraldeck` on Linux,
  `%LOCALAPPDATA%\NeuralDeck` on Windows, or wherever `NEURALDECK_HOME`
  points), which holds `config.json`, the logs and the benchmark history;
* a vLLM environment such as `~/vllm-env`, if you made one for NeuralDeck.

Your model files are never touched by uninstalling.

## Notes on portability

* Process control goes through pids, never through pattern matching: no
  `pkill`, no `lsof`, and nothing that could match the dashboard itself.
* GPU telemetry is merged from whatever answers. Fields nothing can report
  are left unknown, and the panels that need them hide themselves rather
  than showing a permanent dash.
* The launcher reads each server's `--help` and only passes flags that
  build accepts, so upstream builds, forks and vLLM all work.

## Documentation site

`docs/` holds the GitHub Pages site
(**Settings → Pages → Deploy from a branch → `main` / `/docs`**).
Edit `docs/template.html` for the overview, screenshots, and installation
guide, or this README for the full reference. Rebuild `docs/index.html`
after changing either source.

```bash
python3 docs/build.py        # needs markdown-it-py: pip install markdown-it-py
```

## Credit

The dashboard, prompt lab and benchmark UI come from the NeuralDeck deck
built for a Strix Halo box; this package is that work made standalone and
cross-platform.

## License

MIT. See [LICENSE](LICENSE).
