# sheng 本机 DDR12 内存扩展

此 fork 分支保存 Xiaomi Pad 6S Pro（sheng）的本机 DDR12 内存修改，属于
macOS 27.3 / 26C5035r、XNU 12377.121.6 的实验性源码快照，Core 基线为
`47657585ad2b`。

## 源码与配套固件

`profiles/os/macos-27.3-26C5035r/patches/xnu-12377/window-outside-memory-adoption.patch`
把已有窗口外内存实现扩展为低于 4 GiB、低于 `gPhysBase` 和高于 bootstrap
管理窗口的三段，配套扩展物理映射窗口、pmap 页记账及 canonical-page radix
边界。现有 macOS series 已选择该补丁。补丁代码与整理时集成树相同，只更新了
过时的说明文字。

配套使用 `DinnerABC/uefi-sheng` 的 `feat/sheng-ddr12-memory` 分支，其基线为设备
工作流固定的 `4e782bdcb040f3e5b1754b7f11f28a75e1a98871`。固件根据 ABL 的 DDR12
RAM bank 与保留区裁剪原映射，保留 initrd/FDT，导出已核对的高地址空闲区，并阻止
后续 DXE 再添加 DDR12 内存。DDR12 输入校验失败会停止；8 GiB 走独立的原实现。
配套内存分支不含日志与菜单改动。

loader 需提供 `darwinboot-memory-outside` 及保留区属性。使用所选 Core 锁定的
DarwinBoot，不独立升级组件。`memory-outside=0` 只关闭 XNU 收编，不能绕过更早的
固件校验。本分支没有加入设备配置、分区设置、安装身份或二进制输入。

## 验证边界

历史混合集成构建曾读回 `hw.memsize=11486167040` 字节，约 10.70 GiB；这是内核
管理总量，不是空闲内存，也不能作为此独立组合或所有 DDR12 批次的资格证明。
只读探测成功不能单独证明独占归属或 DMA 安全。

本次整理验证了两个补丁的语法；窗口外补丁在当前已应用 XNU 文件的临时副本中反向
检查通过，swap 候选在其三个当前基线文件的临时副本中正向检查通过。没有修改生成
源码，没有构建内核/固件镜像，没有连接、刷写或重启设备。

固件原有 host harness 尚未适配新增 FDT API，原样运行无法编译。本次用已安装的
上游 libfdt 做临时适配，在 Homebrew Python 3.14 下严格 Clang 编译和 UBSan 通过
原有 8 GiB 用例；这不覆盖 DDR12 资格验证。DDR12 非法输入、内存归属、外设并发、
压力及睡眠唤醒，仍需在记录完整输入组合后进行硬件验证。

## 未启用的 swap 候选

`macos-bounded-compressor-swap.patch` 用独立提交保存，供后续审查与开发；刻意没有
加入 `patches/xnu/series`。它针对带 CONFIG_FREEZE 的小 VA ARM64 macOS，增加
75% 触发、两者均降至三分之二后解除的压缩器容量滞回策略，接通普通换出与 I/O
节流，保留紧急容量保护。显式加入 series 后可读取新增只读计数，也可用
`vm-compressor-capacity-swap=0` 关闭策略。该候选未完成内核构建、启动或磁盘
swapout/swapin 往返验证。仅检出此分支不会启用；历史零交换计数不等于交换通过。
