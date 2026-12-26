# QcaBluetooth

Qualcomm WCN7850 Bluetooth driver for XNU. Runs the Linux `btqca.c` controller startup sequence over a Qualcomm GENI UART and bridges H4 frames to Apple's native `bluetoothd` stack through `UART.SK`.

| Field | Value |
| --- | --- |
| Repository | [UniXNU/QcaBluetooth](https://github.com/UniXNU/QcaBluetooth) |
| Hardware | Qualcomm WCN7850 UART Bluetooth controller, Qualcomm GENI SE UART |
| Supported OS profiles | iPadOS 27.0.1 (`24A446`), macOS 27.3 (`26C5035r`) |
| Verified devices | `sheng` (Xiaomi Pad 6S Pro) |
| Adaptation guide | [Bluetooth adaptation](/porting/bluetooth) |

## Capabilities

- **Native Apple stack**: Pairing, key storage, BLE, Continuity, and A2DP audio profiles run in stock `bluetoothd`.
- **BLE Continuity and RPA**: Supports BLE Resolvable Private Address (RPA) handling needed for Continuity features alongside standard BLE peripherals.
- **Wi-Fi and AWDL coexistence**: Shares WCN7850 power rails with [Ath12kWifi](/drivers/ath12k-wifi) (`sheng_wcn_power_get`/`put`) and coordinates coexistence during active Wi-Fi and AWDL/AirDrop traffic.
- **GENI SE DMA**: Uses four 2048-byte RX buffers and one 4096-byte TX buffer with in-band sleep (IBS) framing on a single protocol executor.

## Layout

| Path | Contents |
| --- | --- |
| `include/qbt.h`, `src/qbt_core.c` | Controller initialization, H4 framing, and IBS on one executor |
| `include/qbt_geni.h`, `src/qbt_geni.c` | GENI SE DMA transport and interrupt handling |
| `include/qbt_transport.h`, `src/qbt_transport.c` | `UART.SK` kernel pipe, backpressure, channel lifetime, and power requests |
| `userland/BlueTool.c` | `com.apple.BlueTool` XPC bootstrap service |
| `userland/Type0.c` | Capability shim reporting HCI features to Apple's native stack |
| `tools/` | Daemon build/patch, signing, source lock, and host checks |

## Kernel interface and tracing

| Interface | Access | Purpose |
| --- | --- | --- |
| `kern.qbt_boot` | Read | Controller boot state |
| `kern.qbt_power_on` | Read | Starts the controller and returns status (read-only for BlueTool sandbox) |
| `kern.qbt_firmware` | Read | Loaded firmware filename |
| `log-bluetooth=3` | Boot arg | Records bounded `[bluetooth hci]` discovery/control frames in the boot log (excluding ACL, audio, and pairing keys) |

## Optional BLE stylus discovery

With QBT_STYLUS_ADV_API available, call `qbt_set_stylus_adv_config` with a static profile table after each successful `qbt_boot` and before enabling the service. With no profiles, the driver forwards the original reports.

A board can match a dock address or a name prefix and an optional vendor prefix. A name match in a scan response lets subsequent reports match the same address and address type. Matching reports use a rebuilt payload and may omit vendor data. These hints support discovery only. Pairing and HID input remain separate.

Run the following checks from the QcaBluetooth repository root. The stylus test should print `PASS ble_adv_fixup_test`. Then check discovery on the target board.

## Host checks

```sh
python3 tools/test-ble-adv.py
python3 tools/test-runtime.py
python3 tools/test-geni.py
python3 tools/build-bluetool.py
python3 tools/build-type0.py
```

See [Bluetooth adaptation](/porting/bluetooth) for board hardware wiring, power sequencing, and device verification.
