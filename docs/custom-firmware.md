# Custom firmware builds

Prebuilt `.fap` binaries for Unleashed and Momentum are attached to each tag under [Releases](https://github.com/1quirino/flipper-nvtop/releases):

- `nvtop_view-unleashed.fap` (Unleashed firmware)
- `nvtop_view-momentum.fap` (Momentum firmware)

Copy the matching `.fap` to `/ext/apps/Tools/` on your Flipper SD card and open **Apps -> Tools -> GPU nvtop**.

## Building from source with `ufbt`

Match the `ufbt` SDK to the firmware running on your Flipper before building (an API mismatch fails to load on device):

```bash
cd app

# Unleashed release channel (e.g. unlshd-095, API 88.26)
ufbt update --index-url=https://up.unleashedflip.com/directory.json -c release
ufbt

# Momentum release channel
ufbt update --index-url=https://up.momentum-fw.dev/firmware/directory.json -c release
ufbt
```

## Autostart notes

- **Unleashed:** external `.fap` apps do not autostart at boot. Pin `GPU nvtop` as a Desktop favorite (Settings -> Desktop -> Favorite Apps) for quick launch.
- **Momentum:** supports autobooting an external app at startup in its Desktop settings.
