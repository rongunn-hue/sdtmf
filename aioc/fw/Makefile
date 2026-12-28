# SDTMF modem firmware for the AIOC hardware (STM32F302 class). Uses the stock AIOC project tree for CMSIS, HAL, startup and TinyUSB:
#   git clone https://github.com/skuep/AIOC && cd AIOC && git checkout 159895a && git submodule update --init --depth 1
# make            -> build/modem/fw.bin   (RX only; PTT pin held low, TX refused)
# make DIAG=1     -> build/diag/fw.bin    (USB info + RAM probe only, fits in 16 KB RAM)
# make TX=1       -> build/modem_tx/fw.bin (adds transmit + PTT; NEVER flash without an explicit go-ahead and a dummy load)
AIOC ?= $(HOME)/aioc_build/AIOC/stm32/aioc-fw
SDTMF = $(abspath ../src/sdtmf)
VAR = modem
EXTRA =
ifeq ($(DIAG),1)
VAR = diag
EXTRA = -DFW_DIAG
endif
ifeq ($(TX),1)
VAR = modem_tx
EXTRA = -DAIOC_ALLOW_TX
endif
B = build/$(VAR)
TU = $(AIOC)/Middlewares/Third-Party/tinyusb/src
HAL = $(AIOC)/Drivers/STM32F3xx_HAL_Driver
CC = arm-none-eabi-gcc
CPU = -mcpu=cortex-m4 -mthumb -mfloat-abi=hard -mfpu=fpv4-sp-d16
INC = -IInc -ISrc -I$(SDTMF) -I$(AIOC)/Drivers/CMSIS/Include -I$(AIOC)/Drivers/CMSIS/Device/ST/STM32F3xx/Include -I$(HAL)/Inc -I$(TU)
DEF = -DSTM32F302xC -DUSE_HAL_DRIVER -DCFG_TUSB_MCU=OPT_MCU_STM32F3 -DSDTMF_SMALL $(EXTRA)
CFLAGS = $(CPU) -Os -g -Wall -Wextra -Wno-unused-parameter -std=gnu11 -ffunction-sections -fdata-sections -fstack-usage $(INC) $(DEF)
SRC = Src/main.c Src/usb_desc.c Src/modem.c Src/audio.c Src/ptt.c Src/led.c Src/radio.c Src/addr.c Src/k5proto.c $(SDTMF)/sdtmf.c \
  $(AIOC)/Src/system_stm32f3xx.c \
  $(HAL)/Src/stm32f3xx_hal.c $(HAL)/Src/stm32f3xx_hal_cortex.c $(HAL)/Src/stm32f3xx_hal_rcc.c $(HAL)/Src/stm32f3xx_hal_rcc_ex.c \
  $(HAL)/Src/stm32f3xx_hal_gpio.c $(HAL)/Src/stm32f3xx_hal_wwdg.c $(HAL)/Src/stm32f3xx_hal_iwdg.c \
  $(TU)/tusb.c $(TU)/common/tusb_fifo.c $(TU)/device/usbd.c $(TU)/device/usbd_control.c $(TU)/class/cdc/cdc_device.c \
  $(TU)/class/dfu/dfu_rt_device.c $(TU)/portable/st/stm32_fsdev/dcd_stm32_fsdev.c
OBJ = $(patsubst %.c,$(B)/%.o,$(notdir $(SRC))) $(B)/startup.o
vpath %.c Src
vpath %.c $(sort $(dir $(SRC)))
all: $(B)/fw.bin
$(B)/%.o: %.c | $(B)
	$(CC) $(CFLAGS) -MMD -c $< -o $@
$(B)/startup.o: $(AIOC)/Src/startup_stm32f302xc.s | $(B)
	$(CC) $(CPU) -c $< -o $@
$(B):
	mkdir -p $(B)
$(B)/fw.elf: $(OBJ) fw_$(VAR).ld
	$(CC) $(CPU) --specs=nano.specs --specs=nosys.specs -T fw_$(VAR).ld -Wl,--gc-sections -Wl,-Map=$(B)/fw.map $(OBJ) -lm -lc -lgcc -o $@
	arm-none-eabi-size $@
$(B)/fw.bin: $(B)/fw.elf
	arm-none-eabi-objcopy -O binary $< $@
-include $(B)/*.d
clean:
	rm -rf build
