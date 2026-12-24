# Ideas for v0.3.1

A list, not a plan: nothing here is decided or designed. v0.2.9 and v0.3.0 stay bug fixes only, so
new features wait here until v0.3.0 is out and stable.

## Put aside earlier

- **Alerts on a phone or in Discord** when the stream stops, the camera drops out, stutter goes on
  or the box restarts (for example through ntfy or a Discord webhook). Today a problem only shows on
  the status page.

## Suggested earlier, not picked so far

- **Open the status page from outside the home**, without opening ports on the router (for example
  through Tailscale).
- **Control Streamlabs or OBS from the box**, for example switch to its own "Be right back" scene.

## New

- **A switch to turn off the preview** on the status page. The preview is a second copy of the stream,
  so without it the box has less to do and the network carries less while the page is open.
  To decide: whether the box remembers it for everyone or each browser for itself.
- **A sound delay that works in both directions.** The setting can only hold the sound back (0 or more
  milliseconds), which helps when the sound is early. When it is late, the picture has to be held back
  instead. To check: what a delayed picture costs in memory, and that the lip-sync test can then set
  either one by itself.
- **Show whether picture and sound are lined up.** The box already stamps both with the time they
  arrive, and players line them up by that. New would be a check on the status page: how far apart the
  two stamps are, so drift during a long stream shows. The delay inside a camera or microphone, before
  anything reaches the box, can't be seen this way; the lip-sync test measures that.
- **Say when the drive reports errors.** The system notices damaged tables on the data partition while it runs, goes on
  without them, and mends them at the next start. The page could say "restart the box when it suits you". Found while
  damaging a virtual box on purpose for v0.3.0.
