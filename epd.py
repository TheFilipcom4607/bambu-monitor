# Waveshare 2.13" e-Paper V4 (SSD1680) driver with full and partial refresh.
#
# displayio's EPaperDisplay only does full refreshes (a ~2.4 s black/white
# flash), so this drives the controller directly, following the sequences in
# Waveshare's epd2in13_V4 driver. The frame is the 4000-byte buffer of a
# displayio.Bitmap(128, 250, 2) in the panel's native portrait orientation:
# 16 bytes per row, MSB = leftmost pixel, bit set = white.

import time

import digitalio

WIDTH, HEIGHT = 122, 250  # native: 122 source lines (padded to 128 bits) x 250 gates


class EPD:
    def __init__(self, spi, cs, dc, rst, busy, baudrate=8_000_000):
        self.spi = spi
        self.baudrate = baudrate
        self.cs = digitalio.DigitalInOut(cs)
        self.cs.switch_to_output(value=True)
        self.dc = digitalio.DigitalInOut(dc)
        self.dc.switch_to_output(value=True)
        self.rst = digitalio.DigitalInOut(rst)
        self.rst.switch_to_output(value=True)
        self.busy = digitalio.DigitalInOut(busy)
        self.busy.switch_to_input()

    def _send(self, command, data=None):
        while not self.spi.try_lock():
            pass
        try:
            self.spi.configure(baudrate=self.baudrate, polarity=0, phase=0)
            self.cs.value = False
            self.dc.value = False
            self.spi.write(bytes((command,)))
            if data:
                self.dc.value = True
                self.spi.write(data)
        finally:
            self.cs.value = True
            self.spi.unlock()

    def _wait(self, timeout=10):
        start = time.monotonic()
        while self.busy.value and time.monotonic() - start < timeout:
            time.sleep(0.005)

    def _reset(self):
        self.rst.value = False
        time.sleep(0.002)
        self.rst.value = True
        time.sleep(0.02)

    def _window(self):
        self._send(0x01, b"\xf9\x00\x00")  # driver output: 250 gates
        self._send(0x11, b"\x03")  # data entry: x+, y+
        self._send(0x44, bytes((0, (WIDTH - 1) >> 3)))
        self._send(0x45, bytes((0, 0, (HEIGHT - 1) & 0xFF, (HEIGHT - 1) >> 8)))
        self._send(0x4E, b"\x00")
        self._send(0x4F, b"\x00\x00")

    def _update(self, mode):
        self._send(0x22, bytes((mode,)))
        self._send(0x20)
        self._wait()
        self._send(0x10, b"\x01")  # deep sleep; RAM is kept for the next partial

    def full(self, frame):
        """Flashing refresh that clears ghosting. Also stores the frame as the
        "previous image" the next partial refresh compares against."""
        self._reset()
        self._wait()
        self._send(0x12)  # software reset
        self._wait()
        self._window()
        self._send(0x3C, b"\x05")  # border waveform
        self._send(0x21, b"\x00\x80")
        self._send(0x18, b"\x80")  # internal temperature sensor
        self._wait()
        self._send(0x24, frame)
        self._send(0x4E, b"\x00")
        self._send(0x4F, b"\x00\x00")
        self._send(0x26, frame)
        self._update(0xF7)

    def partial(self, frame):
        """Updates only the pixels that changed, without the flash."""
        self._reset()
        self._send(0x3C, b"\x80")
        self._window()
        self._send(0x24, frame)
        self._update(0xFF)
