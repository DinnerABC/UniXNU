# ShengHidInput

Start with the [input adaptation procedure](/porting/input) for board inputs, source changes, build integration, and verification order.

Touch, stylus, physical button, and keyboard/trackpad integration with `IOHIDFamily`.

[Source repository](https://github.com/UniXNU/ShengHidInput).

## Capabilities

- **Multi-touch digitizer**: Consumes coherent contact snapshots from [ShengNovatekTouch](/drivers/sheng-novatek-touch).
- **Consumer Control (`0x0C/0x01`) physical buttons**: Reports Power, Volume Increment, and Volume Decrement keys through the HID Consumer Control report (`buttons=1`).
- **Focus Pen / Smart Pen Gen 2**: Publishes active stylus coordinates, pressure, tilt, hover, and barrel button packets with palm rejection.
- **Native Apple `MTCompactV7` multitouch trackpad**: Supports native Apple `MTCompactV7` multitouch trackpad reports on the keyboard cover alongside standard HID keyboard reports for full multi-finger macOS and iPadOS gestures.

The implementation uses board touch/input state and the selected `IOHIDFamily` ABI. Its archive builder reads a qualified prelinked candidate and its ABI records. Board policy and the selected OS ABI are required inputs.

On macOS a separate touch screen service observes IOHIDEventDriver publication through IOKit. A failed report schedules a retry.

## Integration

The catalog records implementation scope, hardware and OS requirements, board dependencies, revision, build stage, outputs, and runtime identifiers. The selected profile orders build commands by dependency.

```sh
./unixnu build kernel -D /path/to/device
```

[Component catalog](/reference/components)

For the arm64e public-source build path and its current linking/runtime limits, see [public-source driver builds](/porting/migration#source-drivers). Historical iOS 17 device results do not qualify this path.

## Xiaomi Focus Pen on sheng macOS {#sheng-focus-pen}

The companion device and ShengHidInput changes support the ordinary Xiaomi
Focus Pen (M80p, BLE HID VID `0x0022`, PID `0x4d80`) on macOS 27.3
(`26C5035r`). Novatek SPI supplies coordinates, range and tilt. Kernel BLE
intake supplies report 5 pressure (`0..8191`) and report 2 key state. Other pen
generations require their own VID/PID and report-layout qualification.

The driver publishes separate Pen and contact-pointer services. During a
primary drag, the contact pointer owns desktop motion; the original Pen
report is released to avoid conflicting WindowServer movement. Explicit
zero pressure, range loss and expiry release contact. The user confirmed
the matched fp1 image fixes tip dragging. This observation does not qualify
every tablet application, reconnect sequence or other pen model.

The device addon supplies `Xiaomi Pen.app` and the root service
`org.unixnu.focus-pen`. Its current input path reads the bounded kernel BLE
telemetry rather than opening a global IOHIDManager input stream. The app
provides three-key actions, scroll/stabilization settings and a magnetic
attachment capsule using board-owned `ShengPenState` snapshots. Pairing
remains owned by Apple bluetoothd; pressure delivery requires system BLE HID
attachment, not only a GATT connection. See [Bluetooth integration](/porting/bluetooth#sheng-focus-pen).

With `payload.runtime.focus_pen = true`, the official runtime builder invokes
the device `scripts/build-focus-pen.py`, merges its `bin`, `Applications`,
LaunchDaemon and Aqua LaunchAgent entries, and enumerates trust hashes after
the merge. It preserves existing addon entries and writes
`focus-pen-service.json`. The app's source and license notices travel with
the bundle. This core change requires the companion device builder and
ShengHidInput implementation.

Run the device's `scripts/check-pen-addon-host.py --core <core-checkout>
--out <empty-directory>` to exercise the actual merge, signed app/daemon,
launch paths, idempotence and trust enumeration. Host checks neither pair a
pen nor install the addon.
