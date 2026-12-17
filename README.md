# xRadioText

**Show the current [xSchedule](https://github.com/xLightsSequencer/xSchedule) song title on a car radio.** xRadioText is an independent Linux companion for synchronized light shows. It reads the active playlist step, adds FM Radio Data System (RDS) information to the show audio, and sends both through one wired stereo output.

A compatible receiver can show two lines like these:

```text
SHOW FM
Winter Overture
```

The first line is the fixed station name (PS). The second is RadioText (RT). You can replace the song title with a welcome message during announcements, between songs, or just before a song ends.

**Prototype status:** A stock BaseWish transmitter and a car radio displayed changing text in a field test. The setup needs a wide audio path. A transmitter can sound excellent and still discard the data. [Try the one-minute receiver test](#try-the-one-minute-receiver-test) before changing anything in your show.

## Rehearse without broadcasting

This branch is for development. The [original prototype](https://github.com/Rauglothgor/xRadioText/tree/d8208115d2ef975775cc4fa05697964ea5235dcb) is the version to compare against. Standard RadioText worked in a car. RT+ and the audio controls have been tested in software only.

Use Python 3.10 or newer on Windows or Linux. In a virtual environment, run these commands from the project folder. On Windows, use `py` instead of `python` if necessary.

```sh
python -m pip install .
xradiotext --rehearse demo.wav --rt-plus --limit
xradiotext-decode demo.wav
```

The built-in demo simulates two playlists, a spoken insert, a pause, a lost connection, dropped audio and recovery. It creates a 192 kHz stereo WAV and `demo.report.json`. Each run needs a new output name. Rehearsal never starts a player, opens an audio device, contacts xSchedule or sends lighting data. It works while a separate show is running.

For the control panel, start a real-time rehearsal and open the printed loopback address in a browser on the same computer:

```sh
xradiotext --rehearse panel.wav --rt-plus --dashboard 0
```

Preview a message, choose **Set message**, then choose **Automatic** to follow the current step again. The override lasts until cleared or the process exits. In rehearsal it changes the file only. The panel closes when the run ends. Without the dashboard the demo renders as fast as the computer allows.

### Measure the delay

Each entry in `timing` shows the simulated cue (`cue_s`), the first poll that picked it up (`observed_s`), the start of the new group sequence (`start_s`) and when the decoder first assembled the complete text (`complete_s`). All are seconds from the beginning of the file. `delay_s` covers the cue through the complete text. Polling is simulated every 350 ms with 20 ms audio blocks. This measures the digital signal. It cannot predict the car's refresh time.

Compare one change at a time with identical cues. These examples adjust the spacing of station-name groups or the RDS amplitude. The defaults are one station group every four groups and 4% of digital full scale. This percentage does not measure RF deviation.

```sh
xradiotext --rehearse baseline.wav
xradiotext --rehearse spacing.wav --ps-interval 6
xradiotext --rehearse amplitude.wav --rds-percent 6
```

More text slots can slow station identification. Compare the decoded group counts, peak and errors. The decoder checks the aligned waveform on both channels and skips the initial synchronization group. It is not a receiver for off-air recordings. A nonzero exit means the run failed, a cue was missed, a message was interrupted before completion or a group failed validation. Inspect the report before relying on the result.

After a separate receiver test, record a CSV with header `event,seconds`. For example, `2,39.8` means the second text appeared 39.8 seconds after WAV playback began. Run `xradiotext-decode receiver.wav --observed car.csv`. The field `after_complete_s` measures the remaining delay after the first complete digital message, including playback, RF reception and display refresh.

### Use your own steps and metadata

Save a local JSON list as `steps.local.json`. The example uses short excerpts so you can check transitions quickly.

```json
[
  {"playlist": "Friday", "step": "Opening", "duration_s": 8},
  {"status": "announcement", "duration_s": 5},
  {"playlist": "Friday", "step": "Finale", "duration_s": 8}
]
```

For a song, use the exact playlist and step names. Other states are `paused`, `stopped` and `offline`. Add `"drop_audio": true` to test missing input. The optional `positionms` and `lengthms` fields simulate a point in a longer song, including the early switch to idle. The excerpt duration alone does not trigger that switch.

A private `songs.csv` can supply titles and artists:

```csv
playlist,step,title,artist
Friday,Opening,Winter Overture,The Lanterns
Friday,Finale,After Dark,Night Train
```

Run the same cue list against a local music file. Omit `--music` to use synthesized tones instead.

```sh
xradiotext --rehearse rehearsal.wav --script steps.local.json --metadata songs.csv --rt-plus --music excerpt.wav
```

Music must be 44.1 kHz, 16-bit stereo PCM WAV and cover the full timeline. Each step can run up to ten minutes and each file up to 30 minutes (about 46 MB per minute). Keep private music, metadata, schedules and reports outside the repository.

### Encoder options

| Option | Behavior |
| --- | --- |
| `--metadata songs.csv` | Matches the exact playlist and step. Ordinary radios show `Title - Artist` when both fit. Unmapped songs use the step name. |
| `--rt-plus` | Adds RT+ title and artist tags for compatible radios. Inserts, idle messages and manual text clear song tags. The encoder omits an artist that exceeds 32 characters or would push the combined text over 63. It never tags a truncated title. |
| `--pty 0` | Program type, 0–29. Leave it at zero unless you know the correct regional code. |
| `--level`, `--compress`, `--limit` | Optional stereo gain leveling, compression and peak limiting before RDS insertion. Use `--limit` when boosting levels. |
| `--bass-db 2 --treble-db -1` | Adjust low and high frequencies, in dB. Both default to zero. |
| `--config settings.local.json` | Load settings such as `{"station":"SHOW FM","rt_plus":true,"limit":true,"lead":18}`. Use underscores in JSON keys. Explicit numeric and text options override the file. Output destinations always come from the command line. |

The wheel installs `xradiotext`, `xradiotext-decode` and a pipe template under `share/xradiotext` in the installation prefix. For a checkout with NumPy installed, the equivalent commands are `python xradiotext.py` and `python xrt_decode.py`. Only the live xSchedule pipe and hardware playback require Linux.

## Will my hardware work?

The key question is whether a **57 kHz** signal can get from the computer to the FM broadcast. The music you hear occupies a much lower frequency range. A 192 kHz sample rate gives the computer room to generate the RDS signal, but it cannot tell you what the analog electronics will pass.

### The setup that worked

| Part | Tested setup | What to look for on yours |
| --- | --- | --- |
| Show player | xSchedule 2026.08 on Ubuntu 24.04 in an unprivileged Proxmox LXC | Linux with access to xSchedule's local web interface and direct access to a playback device. A VM, container or Dell computer is not required. |
| Computer audio | Dell Precision Tower 7810, onboard Realtek ALC3220, Intel HDA controller. Rear green analog line-out. | An onboard or USB sound device that accepts **192,000 Hz, two channels, signed 16-bit PCM** and passes frequencies around 57 kHz at its analog output. Check the specific jack you will use. |
| Linux playback | ALSA `hw:CARD=PCH,DEV=0`, shown as `ALC3220 Analog`. Hardware reported `S16_LE`, 2 channels, 192000 Hz. | Find your own card and device with `aplay -l`. Select the analog output, not HDMI or a digital output on the same card. |
| Connection | Rear line-out → 3.5 mm stereo cable → **Audio In** on the transmitter | A direct wired connection. Skip Bluetooth, microphone inputs, EQ, surround effects and audio paths that convert to 44.1 or 48 kHz after encoding. |
| FM transmitter | BaseWish switchable **1 W / 7 W** model, stock stereo input, no hardware modifications. [Reference listing: B0C9HLSJQR](https://www.amazon.com/dp/B0C9HLSJQR). | Compare the input circuitry and filtering, not the wattage or enclosure. The PCB revision was not recorded. Other units sold under the same name may behave differently. |
| Receiver | Car radio tuned to the test frequency (88.3 MHz) with the station information screen open | A radio that shows changing song or artist text on a known analog FM station. An RDS icon or an eight-character station name alone does not demonstrate RadioText support. |

The Dell reported 44.1, 48, 96 and 192 kHz on its analog playback nodes. The **192 kHz** setting is the one used for the combined output. The original container received access to `/dev/snd/controlC0` and `/dev/snd/pcmC0D0p`. If you use a container, match those nodes to your card and give the player account access. On a normal Linux desktop, start with `aplay -l`.

### Similar setups, different results

- **Good candidate:** A wired 192 kHz analog output feeding an FM transmitter whose stereo input passes 57 kHz. If the input bandwidth is undocumented, the receiver test below is more useful than the brand name.
- **Unlikely to work:** A DAC with a steep analog low-pass filter, or a transmitter that digitizes its input at 44.1 or 48 kHz or filters it to the audible band. Raising RF power cannot restore a filtered-out subcarrier.
- **Different signal required:** A dedicated MPX/composite input expects a complete broadcast multiplex. This program sends ordinary left and right audio with the same RDS signal added to both. It leaves stereo generation to the transmitter. It does not generate the 19 kHz stereo pilot or the stereo difference channel.

## Try the one-minute receiver test

On Ubuntu, install the dependencies, then run the generator from the repository directory. It does not require xSchedule or a connected transmitter.

```sh
sudo apt install python3 python3-numpy alsa-utils
python3 xradiotext.py --test-wav receiver.wav
aplay -l
```

With the show player stopped and a clear signal at the receiver, connect the stereo cable and open the radio's **Text**, **Info** or **RadioText** screen. Replace `PCH` and `0` below if your device differs. Start at a modest input level.

```sh
aplay -v -D hw:CARD=PCH,DEV=0 receiver.wav
```

| Time | What you hear | What the encoder sends |
| --- | --- | --- |
| 0–30 seconds | Low pulsing tone (440 Hz) | `SHOW FM` / `TEST ONE` |
| 30–60 seconds | Higher pulsing tone (660 Hz) | `SHOW FM` / `TEST TWO` |

**Pass:** You hear both tones and see both messages in order. Time the gap between the pitch change and the new text. Repeat from the actual viewing spot. During a separate music test, one title appeared right at the transition and another took about ten seconds. That is why the test holds each message for 30 seconds.

If `aplay` reports a different rate, stop there. While it plays, you can check the actual hardware settings in a second terminal. For card 0, device 0:

```sh
cat /proc/asound/card0/pcm0p/sub0/hw_params
```

Look for `format: S16_LE`, `channels: 2` and `rate: 192000`. A result of `closed` means the device is idle or you checked a different output. The generator refuses to overwrite an existing file.

## Connect xSchedule

The live path runs on Linux. The encoder is the **only** process that opens the sound card. xSchedule continues to drive the lights.

```text
xSchedule  ── 44.1 kHz stereo ──► private audio pipe ──┐
                                                      ├─► xRadioText ─► 192 kHz line-out ─► FM transmitter
xSchedule  ── local playback status ─► step name ─────┘
```

1. **Prepare the playlist.** Save the show in xSchedule and enable its web interface on the same computer. Give each song a unique step name within its playlist. xRadioText reads `xlights.xschedule` once at startup. It uses the step name for FSEQ items with an `AudioFile` attribute. Restart the encoder after editing the schedule.
2. **Create a private pipe.** In a terminal in this repository, use the same Linux account that runs xSchedule. Set `SHOW` to your actual show directory. Leave this terminal open.

```sh
SHOW="/path/to/your/show"
RUNDIR=$(mktemp -d /tmp/xradiotext.XXXXXXXX)
mkfifo -m 600 "$RUNDIR/audio.pcm"
sed "s|@FIFO@|$RUNDIR/audio.pcm|" player.conf.in > "$RUNDIR/player.conf"
echo "$RUNDIR"
```

3. **Start the encoder first.** Use the direct device that passed the test. The example skips a spoken introduction named `intro.wav`.

```sh
OPENBLAS_NUM_THREADS=1 python3 xradiotext.py \
  --show "$SHOW" --pcm "$RUNDIR/audio.pcm" --device hw:CARD=PCH,DEV=0 \
  --station "SHOW FM" --idle "Welcome to the show" --skip intro
```

4. **Start xSchedule in a second terminal.** Substitute the printed directory and the path to your xSchedule executable. Choose the **default** audio output in xSchedule and clear any per-item device overrides. Start a song. This launch changes the audio route only for that process.

```sh
RUNDIR=/tmp/xradiotext.REPLACE_ME
SDL_AUDIODRIVER=alsa ALSA_CONFIG_PATH="$RUNDIR/player.conf" /path/to/xSchedule
```

The pipe expects 44,100 Hz, signed 16-bit little-endian stereo PCM. Keep the configuration path free of spaces. Use the normal audio settings for every other application. To go back, close xSchedule, stop the encoder with Ctrl+C, then start xSchedule normally. Do not start a second player against your live lights.

### What appears on the radio?

| Option | Default | Meaning |
| --- | --- | --- |
| `--station` | `SHOW FM` | Fixed station name, up to eight printable ASCII characters. |
| `--idle` | `Welcome to the show` | RadioText when paused, idle, disconnected, or playing an unrecognized or skipped step. |
| `--lead` | `18` | Seconds **before the end** of a step to switch to idle text. Helps avoid stale titles. A shorter step shows only idle text. Set to `0` to disable this early switch. |
| `--skip` | None | Audio filename without the extension. Repeat for additional interludes. |
| `--pi` | `1234` | Example station identifier in hexadecimal. Use a consistent, distinct identifier for your show. |

Song names are simplified to ASCII and limited to 63 characters. Standard RadioText is the default. Add `--rt-plus` and `--metadata songs.csv` for separate fields. The encoder polls xSchedule roughly every 350 ms. The car decides when to refresh its display.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Music but no text | Verify the car shows RadioText on another FM station. Run the WAV test nearby through direct hardware. Check for a 48 kHz conversion or an input filter before trying a different transmitter. |
| Station name only | Open the receiver's full text screen. A station label is a different RDS field. Try a second receiver. |
| WAV works but live audio does not | Check the pipe path, the xSchedule default device and the 44.1 kHz input format. A rising `padded` count **during music** means audio is missing from the pipe. Silence between songs is expected. |
| Only the welcome message appears | Check the local web server, playback status, saved step name, FSEQ audio assignment and `--lead`. The console prints the selected text every five seconds. |
| Distortion or `Mix overload` | Reduce source peaks before encoding. Allow several dB of headroom. The encoder stops rather than wrapping clipped samples. |
| Data works nearby but not at the viewing spot | Compare reception from both places. Clear music does not guarantee reliable RadioText. |

## Check the encoder without broadcasting

Run `python3 -m unittest -v` in the checkout. For an isolated Linux xSchedule integration test, replace `--device hw:CARD=PCH,DEV=0` with `--capture rehearsal.raw` in the launch command. Use a separate show folder, private pipe and player with lighting output disabled. This records raw 192 kHz S16_LE stereo until you press Ctrl+C. The legacy `SHOW_MONITOR` capture setting is also supported. Without a capture destination, hardware playback requires an explicit `--device`.

For the RT+ field layout, see [redsea's RadioText Plus parser](https://github.com/windytan/redsea/blob/master/src/station.cc). The offline decoder in this project works from the generated WAV without installing redsea.

## Background and credits

[DubManD described feeding RDS into the normal audio input](https://www.reddit.com/r/pirateradio/comments/n0mpd9/comment/gwaujei/) and [using a 192 kHz sound card](https://www.reddit.com/r/pirateradio/comments/n0mpd9/comment/gwrivhs/). [Jauvo's CZE-7C test](https://www.reddit.com/r/pirateradio/comments/nfeoqr/comment/gyli16b/) left stereo generation to the transmitter. These reports inspired the hardware test. They do not establish that every BaseWish or CZE-7C revision has the same input circuit.

RDS group, checkword and pulse generation are adapted from Jonathan Olds' [JMPX](https://github.com/jontio/JMPX/tree/c8a3c5f1fd04577a9b7ce3fb0bf675831f86af96/libJMPX). See the [original MIT notice](JMPX-LICENSE.txt). xRadioText is independent of the xLights project. No Stereo Tool installation or xSchedule source modification is needed.
