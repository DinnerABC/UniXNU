# Local sheng DDR12 memory extension

This fork branch preserves the local DDR12 memory work for Xiaomi Pad 6S Pro
(sheng). It is an experimental source snapshot for macOS 27.3 / 26C5035r,
XNU 12377.121.6, based on UniXNU `47657585ad2b`.

## Source and paired firmware

`profiles/os/macos-27.3-26C5035r/patches/xnu-12377/window-outside-memory-adoption.patch`
extends the existing outside-memory patch to three spans: below 4 GiB,
below `gPhysBase`, and above the bootstrap-managed span. It extends the
physical aperture, pmap page bookkeeping and canonical-page radix bounds.
The normal macOS patch series already selects this patch. The patch payload
is identical to the local integration source at the time of this snapshot;
only its descriptive preamble was refreshed.

Pair it with `DinnerABC/uefi-sheng`, branch `feat/sheng-ddr12-memory`, based
on the device workflow's firmware revision
`4e782bdcb040f3e5b1754b7f11f28a75e1a98871`.
The firmware uses ABL's DDR12 RAM banks and reservations to clip the existing
map, retain the initrd/FDT, expose verified-free high-bank runs, and suppress
the later DXE additions for DDR12. Invalid DDR12 input stops in firmware.
The qualified 8 GiB path remains a separate code path. Logger/menu changes
are excluded from the paired memory branch.

The loader must supply `darwinboot-memory-outside` and its retained ranges.
Use the selected Core's pinned DarwinBoot dependency, rather than upgrading
components independently. `memory-outside=0` disables XNU adoption; it does
not bypass earlier firmware validation. No new device configuration,
partition settings, installation identities or binary inputs are included.

## Validation boundary

Historical mixed local builds reported `hw.memsize=11486167040` bytes
(about 10.70 GiB). This is managed memory, not free memory, and it does not
qualify this isolated source combination or all DDR12 hardware variants.
Read-probe success alone does not prove exclusive ownership or DMA safety.

During source organization, both patch files passed syntax parsing. The
outside-memory patch passed reverse application against a temporary copy of
the current applied XNU files. The swap candidate passed forward application
against temporary copies of its three current baseline files. No generated
source was modified. No kernel/firmware image was built and no device was
accessed, flashed or restarted for this snapshot.

The firmware's original host harness predates the new FDT API calls and
cannot compile unchanged. A temporary adapter using the installed upstream
libfdt and the same 8 GiB test cases passed strict Clang compilation and
UBSan under Homebrew Python 3.14. This covers the existing 8 GiB cases, not
DDR12 qualification. DDR12 malformed input, ownership, peripherals, pressure
and sleep/wake still need hardware qualification with a recorded full input
combination before deployment.

## Inactive swap candidate

`macos-bounded-compressor-swap.patch` is preserved in a separate commit for
review and future work. It is deliberately absent from `patches/xnu/series`.
It adds a 75% activation / two-thirds release hysteresis policy for bounded
compressor capacity on small-VA ARM64 macOS with CONFIG_FREEZE, including
ordinary swap admission and I/O throttling. Emergency limits remain intact.
The candidate exposes read-only counters and supports the boot disable
argument `vm-compressor-capacity-swap=0` once explicitly selected in a series.
It has not been kernel-built, booted or disk-swap-roundtrip qualified. Merely
checking out this branch does not enable it. Do not treat historical zero
swap counters as proof of successful disk exchange.
