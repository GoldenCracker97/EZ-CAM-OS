# Microphone chooser — design

Date: 2026-12-20
Status: Approved in conversation

## Intent

Let the user pick which microphone the stream uses, from a dropdown on the
status page, the same way the camera is picked. Today the box always decides
by itself. That automatic choice stays the default and is unchanged.

## What the user sees

```
MICROPHONE
Use this microphone
[ Automatic (USB mic first)        ▾ ]
  Automatic (USB mic first)
  AT2020USB+
  HD Pro Webcam C920 (webcam)
  Cam Link 4K (camera's HDMI audio)
  No microphone (silent)
```

## Rules

- New setting `mic` in `ezcam.conf`: `auto` (default), `none`, or a microphone
  name as shown on the status page. The dropdown saves the same setting.
- **Automatic** is today's behaviour: a dedicated USB mic first, then the
  selected webcam's built-in mic, otherwise silent audio. It never picks the
  Cam Link's HDMI audio.
- **A named microphone** is used whenever it is plugged in, whatever else is
  connected. Names match without regard to upper or lower case.
- **Cam Link HDMI audio** (the camera's own mic) can be chosen by name. This
  is new: until now it was ignored completely.
- **No microphone** sends silent audio.
- If the chosen microphone is not plugged in, the box uses Automatic and says
  so on the status page ("Chosen microphone not found, using automatic choice").
- The NUC's own audio jack is never listed (only USB audio devices are).
- Changing the microphone restarts the stream, like changing the camera.

## Non-goals

- Mixing two microphones, volume or gain controls.
- Telling apart two microphones with the same name (the first one is used).

## Approaches

1. **A `mic` setting plus a dropdown (chosen).** Mirrors the camera chooser, so
   the stick file and the status page stay in step and the code paths match.
2. **Dropdown only, kept in memory.** Simpler, but the choice would be lost at
   every restart and could not be set from the stick.
3. **A priority list setting.** More flexible, but harder to explain and not
   asked for.

## Also in this change (noise seen in the first hardware test)

- Stopping the stream on purpose no longer logs "Failed with result 'exit-code'".
- MediaMTX's unused MoQ listener is turned off.
