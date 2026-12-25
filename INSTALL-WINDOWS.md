# Install on Windows

OpenSky still calls itself Freefall inside, so the app is named Freefall. "The Freefall folder" means the folder you downloaded.

You ask, it clicks and types. GPT-6.1 Terra (your ChatGPT plan) or Gemini 4 Hydrogen (your Google plan) does the planning.

## Install

Unzip the download first (right-click it, **Extract All**) and put the Freefall folder where it can stay, for example in your user folder. Not in Program Files: Setup needs to write in it.

1. Python and Node.js: `winget install Python.Python.3.12` and `winget install OpenJS.NodeJS.LTS`
2. In a new terminal: `npm install -g @openai/codex`
3. `codex login`, then choose **Sign in with ChatGPT**
4. Double-click **Setup.cmd** in Freefall's top folder. It downloads the parts and the speech model. You can run it again at any time; it keeps your settings.

The `.cmd` files work only from the top folder. Is one not there? Copy it from `setup\windows`. If you move the folder, run Setup again.

If Windows will not open Setup.cmd because it was downloaded: delete the unzipped folder, right-click the zip, choose **Properties**, tick **Unblock**, and unzip it again. Do that only if you trust where you got it.

**Speech on an NVIDIA card:** Setup adds it when it finds a card (3 GB more). `freefall speech-model test` shows where speech runs and how fast. `stt_device = "cpu"` in the settings turns it off; deleting the folder `.venv\gpu-speech` removes it.

## First try: a dry run

Double-click **Freefall (dry run).cmd** and ask: *open Notepad and type hello*. It shows the steps and never touches the mouse or keyboard. It does ask the model, so a picture of your screen is sent.

Looks right? Close it and open **Freefall.cmd**. The first time it says what is sent where and asks if that is fine. Stay away from email, banking and anything you cannot undo until you trust it.

## Use it

- **Type** in the box and press Enter.
- **Talk**: hold **Ctrl+Win**, speak, let go. Your voice becomes text on this computer.
- **Stop**: press **Esc twice**, or click Stop.
- Moving the mouse or typing pauses it. It goes on when you leave them alone.
- It asks before it sends, deletes, buys or signs in. No answer means no.
- A new request replaces the one that is running.
- Start with an app or website ("open Spotify and ...") and it opens while you are still talking. Everything else waits until you let go of the keys.
- Longer text is pasted, and your clipboard is put back right after. Not if it holds a picture or files: then it types. Some clipboard tools keep a copy of what was pasted.

## What it sends, and what that costs

- During a task, pictures of your whole screen and the names of its buttons go to OpenAI, or to Google with Hydrogen.
- **Before you finish asking**, your words so far and a picture of the screen are sent too, so it can start sooner. This costs one or two short extra model calls per request. Off: `guess_first = false`. Hydrogen does not do this.
- After a planned task it looks at the screen once more before it says done: one extra model call. Off: `check_done = false`.

Speeds come from simulations, not from a real PC with a real plan.

- **First action:** 0.03 s after you let go of the talk keys when the model has worked out the first step in time (13 of 15 requests). When it has not, you wait for its answer: 0.35 to 4 s. An app you name first usually opens before you finish talking. (Windows only.)
- **Tasks:** 99 of 100 pretend tasks right, on ones it was not tuned on. The pretend apps are slow, lose keys and show popups. This tests Freefall, not how clever the model is: expect more misses in real use.
- **A new 10-step task:** about 5 s, with about 2.4 s of that waiting for Terra. **One it has done before:** about 2.5 s.
- **Clicking the same thing again and again on Windows:** about 3,300 to 3,600 clicks a minute, 1,200 of 1,200 right. Other clicks: about 400 a minute.

## Switch to Hydrogen

1. In PowerShell: `irm https://antigravity.google/cli/install.ps1 | iex`
2. In a new terminal, run `agy` once and sign in. Freefall never sees that sign-in.
3. In Freefall's panel, open the settings and pick **Hydrogen**. It asks again what may be sent, because it now goes to Google.

If your Google plan has no Hydrogen, the newest Gemini Flash is used. To get an error with the list of your models instead, write `provider = "antigravity:gemini-4-hydrogen"`.

**To start tasks in Antigravity's own window:** run `.venv\Scripts\freefall antigravity connect` in Freefall's folder. It shows what it will add to Antigravity's settings file and asks first. Keep Freefall open while you use it.

## Settings

`%USERPROFILE%\.config\freefall\config.toml`. Each line says what it does. Restart Freefall after a change. The model, Fast mode and thinking while you ask can also be changed in the panel.

Had Freefall before? Setup kept your old file. It lists the settings that are new and what each does.

`codex_speed = "fast"` answers sooner but uses up your ChatGPT plan faster, so it is off.

## When something fails

Run the commands in Freefall's folder.

| What you see | What to do |
|---|---|
| Not sure what is wrong | `.venv\Scripts\freefall doctor` |
| No panel appears | Open the minimized black window in the taskbar: it says why |
| "Run Setup.cmd first" or "Stopped: ..." | Do what the line says, then run Setup.cmd again |
| Codex not found or not signed in | Repeat steps 2 and 3, restart Freefall |
| Your plan does not have the model | `provider = "chatgpt:default"` |
| "Voice is not ready" | `.venv\Scripts\freefall speech-model install parakeet:v3`. Typing works without it |
| It cannot click in one app | That app probably runs as administrator. Do that step yourself |
| Speech or screen capture acts up | Add `stt_device = "cpu"` or `capture_backend = "mss"` to the settings |
| A task it remembers now goes wrong | `.venv\Scripts\freefall plans --clear` |

What is new and what is untested: `setup/CHANGES.md`
