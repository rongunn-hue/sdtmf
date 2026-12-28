# Radio side

## F4HWN on the UV-K5 V3: keep the audio high-pass filters off
The server needs to read and write one radio-chip register (REG_2B). F4HWN can do that over serial when built with two options, but it clears
the register itself at times; `f4hwn_v5.4.0_keep_highpass.patch` keeps the two filter bits as the host set them. After power-up they are zero
(filters on), so the radio behaves as before until a program asks.

Source: https://github.com/armel/uv-k1-k5v3-firmware-custom , tag v5.4.0 (commit 786318453f7421cb06792ec0990e2ba00353a476), under its own licence.
No firmware binaries are published here.
```
git apply f4hwn_v5.4.0_keep_highpass.patch
git apply f4hwn_v5.4.0_gcc10.patch          # only for older toolchains (GCC 10)
cmake --preset Fusion -G "Unix Makefiles" -DENABLE_EXTRA_UART_CMD=ON -DENABLE_UART_RW_BK_REGS=ON
cmake --build build/Fusion -j8
```

## Flashing through the AIOC (V3 only)
**You can brick a radio.** Back up the EEPROM/calibration first, use a charged battery, and keep a known good image to return to. This is for the
UV-K5 V3 family (bootloader 7.00.07) only; the tool refuses other bootloaders. Needs `pyserial`.
```
python3 k5v3flash.py verify firmware.bin               # offline check
python3 k5v3flash.py check                             # radio in flash mode (hold PTT while powering on); sends nothing
python3 k5v3flash.py flash firmware.bin --yes-write
```
The protocol was re-implemented from the reference in `knoinok/quansheng_toolkit`. `k5pack.py` and `inspect_fw.py` read packed firmware files as data.

The high-pass filters shape transmit audio too. Turning them off is a change from how the radio was designed to transmit; nothing here has been
measured for spectral compliance. That is your responsibility.
