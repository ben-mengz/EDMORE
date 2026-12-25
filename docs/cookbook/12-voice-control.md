# 12. Operate the twins by voice

[Cookbook](README.md) · Previous: [11. User manual of the digital twins](11-twin-manual.md)

Type `/talk` in a conversation and speak. The assistant looks at the screen and works the twin's page with the real
mouse and keyboard after a phrase is recognized: "Set the voltage to 10 kilovolts, then switch the beam on."

The plugin behind it is called MicDive. It works in the way of OpenAI's Skydive, but it is open source and uses the model
you chose in EDMORE. It is built on [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive), the open re-creation of Skydive
(Nie et al., [arXiv:2612.35593](https://arxiv.org/abs/2612.35593)). The main addition: the model gets a numbered list of the buttons
and fields in the window in front, so it says *click #12* instead of guessing a position, and reads each changed field
back.

## Before the first time

1. **A model that sees pictures.** Control panel → **Models** → **Open model settings** → **Test**, tick **Send pictures
   from tools to the model** and **Save**. It is off at first, also for HU LLM. Without it `/talk` says so and does not
   start.
2. **Internet access, once.** The first `/talk` downloads its Python packages and the speech recognition (about 230 MB).
3. **macOS: three permissions.** `/talk` opens the right page of System Settings: switch **EDMORE** on under
   **Accessibility** and **Screen Recording**, and allow the **Microphone**. Control panel → **Settings** →
   **Permissions** shows what is allowed. macOS can forget this when you install a new version. Windows needs none of this
   except the microphone, which it may block under **Settings → Privacy & security → Microphone**.
4. **Linux:** an X11 session and some system packages, on Debian or Ubuntu:
   `sudo apt install libportaudio2 python3-gi gir1.2-atspi-2.0 python3-tk`.

## Use it

1. Open the twin's window (**Open twin** on its card), so that its page is visible.
2. In the workspace, type `/talk`. A clay-coloured drop appears at the bottom of the screen and moves
   with your voice; the line below it says when it listens and shows what it heard. A light at the pointer shows where it
   works.
3. Say what you want, in English, Chinese, Cantonese, Japanese or Korean.

| You want to | Do this |
|---|---|
| Interrupt | Say "stop" or "停", select **Stop** beside the text, or press Esc (macOS, Windows) |
| Correct yourself | Begin with "no", "wait" or "不对": it holds until you have finished |
| End | Type `/talk` again, or select **Quit** beside the text. The conversation then shows what was heard |

`\talk` and `、talk`, which a Chinese input method gives, work too.

## Keep in mind

- **It uses the real mouse, in every program**, not only in the twins. The twins are simulations, but a click in another
  window is real. Do not use `/talk` on a computer where software of a real instrument is open.
- In a noisy room it may act on what others say.
- Speech is recognised on your computer. The recognised words and pictures of your screen go to the model you chose.
- You cannot use the mouse for something else meanwhile.
- Control panel → **Plugins** → **MicDive: voice control (/talk)** switches it off.

## How it is made

| Part | From |
|---|---|
| Mouse, keyboard, screenshots, voice session | [MiniSkydive](https://github.com/MiG-NJU/MiniSkydive) (Apache-2.0), changed |
| Reading the buttons and fields of a window | [MacOS-MCP](https://github.com/CursorTouch/MacOS-MCP) and [Windows-MCP](https://github.com/CursorTouch/Windows-MCP) (MIT); AT-SPI on Linux |
| Speech recognition | [SenseVoice Small](https://github.com/FunAudioLLM/SenseVoice), by the FunASR / FunAudioLLM team of Alibaba Group ([model licence](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)), through [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) |
| Telling speech from silence | [Silero VAD](https://github.com/snakers4/silero-vad) |
| Command `/talk`, access to the model | [DeepSeek Harness](https://github.com/deepseek-ai/deepseek-harness) |

The idea of a living shape with a line of text below it comes from Skydive; the drop and its motion are drawn by MicDive's
own code.

The code is in [`client/packages/micdive`](../../client/packages/micdive/PROVENANCE.md) (Apache-2.0). It is
not a product of OpenAI; Skydive is a product of OpenAI.
