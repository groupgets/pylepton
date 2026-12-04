import ctypes
import importlib
import struct

import numpy as np
import pytest

from pylepton import Lepton
from pylepton.ioctl_numbers import _IOC_SIZEMASK, _IOC_SIZESHIFT

lepton_module = importlib.import_module("pylepton.Lepton")

XFER = struct.Struct("=QQIIHBBI")
SPI_MESSAGE_0 = lepton_module._IOW(lepton_module.SPI_IOC_MAGIC, 0, 0)
PACKET_BYTES = 164
DISCARD = 0x0F00

def packet(packet_id, pixels):
  return struct.pack(">HH80H", packet_id, 0, *pixels)

def frame_packets(image, row20_id=20):
  return [packet(row20_id if r == 20 else r, image[r]) for r in range(60)]

def pattern():
  return (np.arange(60 * 80, dtype=np.uint16).reshape(60, 80) * 3) & 0x3FFF

class FakeSpi:
  def __init__(self, packets):
    self.packets = list(packets)
    self.transfers = 0

  def ioctl(self, fd, request, arg, mutate=False):
    if request & ~(_IOC_SIZEMASK << _IOC_SIZESHIFT) != SPI_MESSAGE_0:
      return arg
    count = ((request >> _IOC_SIZESHIFT) & _IOC_SIZEMASK) // XFER.size
    total = 0
    for i in range(count):
      _, rx_buf, length, _, _, _, _, _ = XFER.unpack_from(arg, i * XFER.size)
      assert length == PACKET_BYTES
      data = self.packets.pop(0)
      ctypes.memmove(rx_buf, data, length)
      self.transfers += 1
      total += length
    return total

@pytest.fixture
def spi(monkeypatch, tmp_path):
  def install(packets):
    fake = FakeSpi(packets)
    monkeypatch.setattr(lepton_module, "ioctl", fake.ioctl)
    return fake, str(tmp_path / "spidev")
  return install

def test_capture_returns_frame(spi):
  image = pattern()
  fake, dev = spi(frame_packets(image))
  with Lepton(dev) as lepton:
    data, frame_id = lepton.capture()
  assert data.shape == (60, 80, 1)
  assert np.array_equal(data[:, :, 0], image)
  assert frame_id == image.sum()
  assert fake.packets == []

def test_capture_skips_discard_packets(spi):
  image = pattern()
  discard = packet(DISCARD, [0xFFFF] * 80)
  fake, dev = spi([discard, discard] + frame_packets(image))
  with Lepton(dev) as lepton:
    data, _ = lepton.capture()
  assert np.array_equal(data[:, :, 0], image)
  assert fake.transfers == 62

def test_capture_retries_garbage_frame(spi, monkeypatch):
  sleeps = []
  monkeypatch.setattr(lepton_module.time, "sleep", sleeps.append)
  image = pattern()
  garbage = frame_packets(np.zeros((60, 80), dtype=np.uint16), row20_id=0x0123)
  fake, dev = spi(garbage + frame_packets(image))
  with Lepton(dev) as lepton:
    data, _ = lepton.capture()
  assert sleeps == [0.185]
  assert np.array_equal(data[:, :, 0], image)
  assert fake.packets == []
