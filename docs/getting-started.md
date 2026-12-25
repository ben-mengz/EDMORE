# Getting started

[Documentation home](../README.md) · Next: [Ports, MCP servers and the MCP tools](twins-ports-and-tools.md)

This guide takes you from the installer to asking the assistant to work with the two digital twins.

> **Outside the HU Berlin network?** The default model, HU LLM, answers only inside the HU network. Set up
> [your own model](#use-your-own-model) first, or the assistant cannot answer.

## Install

The installers are not signed with a paid Apple or Microsoft certificate, so your computer warns you the first time you
open the app. The app is safe to open; the steps below tell your computer you trust it. You only do this once per
version.

### macOS (Apple Silicon)

Needs **macOS 14 (Sonoma) or later**. The app's Python includes abTEM for the full simulation, and abTEM's FFT
library (pyFFTW) is published for Apple Silicon only from macOS 14 on; on older macOS the first launch cannot set up
the Python environment.

_Not tested yet with a downloaded installer: these are the usual steps for an unsigned app._

1. Open `EDMORE-<version>-arm64.dmg` and drag the app to **Applications**.
2. Open the app from **Applications**. macOS says it cannot verify the app. Select **Done** (or **Cancel**), not
   **Move to Trash**.
3. Open **System Settings → Privacy & Security** and scroll down to **Security**. Next to *"EDMORE" was
   blocked*, select **Open Anyway**, then **Open Anyway** again and enter your Mac password.

On macOS 14 or earlier you can instead right-click (or Control-click) the app in **Applications**, choose **Open**, then
**Open**.

If macOS says the app **is damaged and can't be opened**, or **Open Anyway** does not appear, open **Terminal** and run:

```sh
xattr -dr com.apple.quarantine "/Applications/EDMORE.app"
```

Then open the app normally.

### Windows

1. Run `EDMORE Setup <version>.exe`.
2. If a blue **Windows protected your PC** window appears, it shows only **Don't run** at first. Select **More info**
   (the link under the text), then the **Run anyway** button that appears.
3. Follow the installer. You can change the install folder.

If your browser blocks the download, keep it: in Edge open **Downloads**, then **…** next to the file → **Keep** →
**Show more** → **Keep anyway**. On a computer your institute manages, an administrator may have to allow the app.

### Linux

On Linux there is no installer, and you do not need one, whatever your distribution. In a terminal of your desktop
session run:

```sh
curl -fsSL https://raw.githubusercontent.com/ben-mengz/EDMORE/main/run-linux.sh | bash
```

The first run downloads the source, a pinned Node.js and Electron into
`~/.local/share/edmore`, prepares the app and starts it; on its first start the app installs its own Python. Plan for about 3 GB of disk.
Nothing goes outside your home folder and no
`sudo` is needed. Run the same command again to start the app later: it pulls the newest version first, so it also is
the update. From a clone of the repository, `./run-linux.sh` uses that clone instead.

What your computer needs: x86_64 or arm64, `git`, `curl`, a desktop session (X11 or Wayland), and the libraries
Electron uses. The script names any that are missing and the package to install. For skill scripts the assistant uses
a sandboxed shell, which needs `bubblewrap` (`sudo apt install bubblewrap`, `sudo dnf install bubblewrap`) unless the
kernel enforces Landlock. Where the kernel does not let Electron use its own sandbox (Ubuntu 23.10 and newer, or when
run as root), the script starts it with `--no-sandbox`.

Settings are environment variables in front of `bash`, e.g. `curl … | EDMORE_UPDATE=0 bash`: `EDMORE_HOME` (install
folder), `EDMORE_BRANCH`, `EDMORE_UPDATE=0` (start without pulling) and `EDMORE_NO_SANDBOX=1`. To remove everything:
`rm -rf ~/.local/share/edmore "$HOME/.config/EDMORE Desktop"` (the second folder is your data).

### First launch

The first launch downloads the assistant and Python packages, so it needs internet access and can take a few minutes.
Later launches take seconds.

When setup finishes, the app starts both digital twins and their MCP servers, then the assistant, and opens two
windows: the **control panel** and the **workspace** (the conversation). The default model is **HU LLM**, which needs
no personal key but answers only inside the HU Berlin network. Anywhere else, [use your own model](#use-your-own-model).

## The control panel

The control panel is the app's home. Open it again any time with `Cmd+,` (Windows: `Ctrl+,`) or from the menu bar
(Windows: system tray) icon. Closing the windows keeps the app and the twins running there; `Cmd+Q` (Windows: `Ctrl+Q`)
or **Quit Completely** stops everything.

| Tab | What it is for |
|---|---|
| **Overview** | The assistant, and one card per twin with its status, every port, and **Open twin**, **Python Workbench**, **Edit MCP tools**, **Start/Stop twin**. Below them, one entry for each way to extend the assistant. |
| **Twins & ports** | Change any port, and copy the snippets that connect other harnesses to the twins |
| **MCP servers** | Switch each MCP server on or off, and connect your own |
| **Plugins** | Install a Cordis plugin |
| **Skills** | Import or write a skill |
| **Models** | Use your own model |
| **Settings** | The assistant's port |

Every port, and how to use it, is in [Ports, MCP servers and the MCP tools](twins-ports-and-tools.md).

## The twins

Both twins start with the app, and the assistant can use both right away, through their built-in MCP servers
`tem_twin` and `sem_twin`. Nothing needs registering or approving.

- **TEM:** select **Open twin** on its card. It starts cold, as the real instrument would be: insert the specimen
  holder, wait for the vacuum, open the column valves and switch the beam on (or ask the assistant to).
- **SEM:** select **Open twin** on its card to watch it in a window. It starts ready to image.

Closing a twin's window keeps its simulation running. **Stop twin** on its card ends it. See
[Digital twins](digital-twin.md).

## Ask the assistant

Try one of these:

- `What is the status of the TEM twin?`
- `Take an SEM image and describe what you see.`
- `Measure the beam on the TEM.`

## Change the model

Use the selector under the message box, or **Settings → Models**. The app is in English only.

## Use your own model

Any server with an OpenAI-compatible API works: vLLM, Ollama, LM Studio, OpenRouter, OpenAI, or your university's
gateway. You need its base URL (usually ending in `/v1`), a model name and, if it asks for one, an API key. Keys are
saved only on your computer.

1. Control panel → **Models** → **Open model settings**. The workspace opens **Settings → Models**.
2. Select **+ OpenAI-compatible**.
3. Fill in **Name** (anything, for example `my-server`), **Endpoint** (the base URL) and **API key**, then select
   **Find models**: the app asks the endpoint which models it serves (`/models`) and lists them under **Model**. Pick
   one there, so the name is exactly right (the list also appears by itself once you leave the Endpoint or API key
   box). If the endpoint has no model list, type the model name instead; **Test** refuses a name the list does not have.
4. Select **Test**. The app asks the model a few short questions and shows what works: answering, tool calls, reading
   a picture, and each of the four ways servers switch thinking on (`reasoning_effort`, `enable_thinking`,
   `chat_template_kwargs.enable_thinking`, `thinking.type`). This takes up to a minute.
5. The test turns on what worked; change it if you like:
   - **Send pictures from tools to the model**, ticked if it read the test picture. The model then sees the twins'
     images.
   - **Thinking**: the first way that worked, or **Off** if none did. Choose **Off** for faster answers.

   Without a test, both stay off. If you change the endpoint or model, test again.

   ![Models: Find models, Test, and what the test of HU llm3 found](cookbook/images/models-test.png)

   Here HU llm3 answered, called a tool and read the picture, so **Send pictures from tools to the model** is ticked;
   of the four thinking switches only `chat_template_kwargs.enable_thinking` worked, so **Thinking** is set to it.
6. Select **Save**, then **Use**.

The new model also appears in the selector under the message box. If the test shows that tool calls failed, the
model can chat but cannot drive the twins.

In a conversation, each tool call appears as a card between your question and the answer: open it to see the
arguments and the result. Pictures a tool returns are shown under its card, whether or not the model can read them;
click one to enlarge it. If the model thinks, its thinking appears folded above its answer.

## Install a plugin or a skill

- **Plugin:** control panel → **Plugins** → **Install Plugin**. Give an npm package name, or choose a plugin folder or
  a packed `.tgz`. The app asks you to confirm, because a plugin runs inside the assistant. The assistant stops while
  the plugin installs and starts again afterwards. npm packages need internet access. See
  [Developing Cordis plugins](cordis-plugins.md).
- **Skill:** control panel → **Skills** → **Import SKILL.md**, or **Add Skill** to write one.

Plugins and skills are kept when you install a new version of the app.

## Operate the twins by voice

Type `/talk` in a conversation and speak; the assistant works the twins' pages with the mouse while you talk. It needs a
model that sees pictures and, on macOS, three permissions: [recipe 12](cookbook/12-voice-control.md).

## Get a new version

The app updates itself on macOS and Windows. It looks for a new version at start and every 6 hours:

1. **Download update** loads the installer in the background and checks it against the SHA-256 published on GitHub.
2. **Restart and update** stops the twins and the assistant, installs the new version and opens the app again. The app
   never restarts without this click. On Windows, an installation for all users asks for administrator rights.

Everything is also under control panel → **Settings** → **Updates**, where you can switch the automatic check off. The
app follows EDMORE releases; the frozen hackathon version is a separate app with its own updates. On a Mac, it must be in
**Applications** (not opened from the dmg or Downloads). On Linux, run the start command again.

### By hand

Needed if an update fails, and once if you have "Microscopy Hackathon 3" (0.5.0 or older), which does not update to
EDMORE. EDMORE takes over its data (models, keys, conversations, plugins, skills, ports). Do not go back to the old app
afterwards; remove it (Mac: move it to the Trash; Windows: **Settings → Apps**):

1. Quit the app completely: menu bar (Windows: system tray) icon → **Quit Completely**.
2. Install the new version the same way as above (Linux: run the command again, it updates itself). On a Mac, replace the old app in **Applications**; on Windows, run
   the new installer over the old one.
3. Allow it again ([macOS](#macos-apple-silicon) or [Windows](#windows)), because each version is a new download.

The first launch of a new version repeats the setup download. Your conversations, settings, models, ports, edited
MCP tools, plugins and skills are kept.

## Next

- [Cookbook](cookbook/README.md): worked examples for each way to use the app
- [Ports, MCP servers and the MCP tools](twins-ports-and-tools.md)
- [Digital twins](digital-twin.md)
- [Write your own plugin](cordis-plugins.md)
