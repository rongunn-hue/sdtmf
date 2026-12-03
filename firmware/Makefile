# Built OFF the share by ../../build.sh (the share is mounted noexec).
OPENCM3_DIR ?= $(HOME)/stm32f407_build/libopencm3
BINARY = sdtmfrx
DEVICE = stm32f407ve
OBJS = $(BINARY).o board.o sdtmf.o
include $(OPENCM3_DIR)/mk/genlink-config.mk
CFLAGS = -Os -g -Wall -Wextra -std=gnu11 $(ARCH_FLAGS) -ffunction-sections -fdata-sections
LDFLAGS = --static -nostartfiles -T$(LDSCRIPT) $(ARCH_FLAGS) -Wl,--gc-sections -L$(OPENCM3_DIR)/lib -Wl,-Map=$(BINARY).map
LDLIBS = -Wl,--start-group -lc -lgcc -lnosys -l$(LIBNAME) -lm -Wl,--end-group
PREFIX = arm-none-eabi-
CC = $(PREFIX)gcc
OBJCOPY = $(PREFIX)objcopy
SIZE = $(PREFIX)size
all: $(BINARY).bin
$(BINARY).elf: $(OBJS) $(LDSCRIPT)
	$(CC) $(LDFLAGS) $(OBJS) $(LDLIBS) -o $@
%.bin: %.elf
	$(OBJCOPY) -O binary $< $@
	$(SIZE) $<
%.o: %.c
	$(CC) $(CFLAGS) $(CPPFLAGS) -c $< -o $@
include $(OPENCM3_DIR)/mk/genlink-rules.mk
clean:
	rm -f *.o *.elf *.bin *.map $(LDSCRIPT)
