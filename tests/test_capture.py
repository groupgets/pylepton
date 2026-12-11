import ctypes
import importlib
import struct

import numpy as np
import pytest

from pylepton import Lepton, Lepton3x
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
    self.speed_writes = []

  def ioctl(self, fd, request, arg, mutate=False):
    if request == lepton_module.SPI_IOC_WR_MAX_SPEED_HZ:
      self.speed_writes.append(struct.unpack("=I", arg)[0])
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

@pytest.mark.parametrize("cls", [Lepton, Lepton3x])
def test_speed_override_is_used(spi, cls):
  class Slower(cls):
    SPEED = 10000000
  fake, dev = spi([])
  with Slower(dev) as lepton:
    transfers = len(lepton._xmit_buf) // XFER.size
    speeds = {XFER.unpack_from(lepton._xmit_buf, i * XFER.size)[3] for i in range(transfers)}
  assert fake.speed_writes == [10000000]
  assert speeds == {10000000}

def pattern3():
  return (np.arange(120 * 160, dtype=np.uint32).reshape(120, 160) * 7 & 0x3FFF).astype(np.uint16)

def segment_packets(image, segment, row20_id=None):
  # A Lepton 3 frame is four segments of 60 packets. Each packet holds
  # half an image row, and packet 20 carries the segment number.
  halves = image.reshape(240, 80)[(segment - 1) * 60:segment * 60]
  if row20_id is None:
    row20_id = (segment << 12) | 20
  return [packet(row20_id if r == 20 else r, halves[r]) for r in range(60)]

def frame3_packets(image):
  return [p for s in range(1, 5) for p in segment_packets(image, s)]

def test_lepton3_capture_returns_frame(spi):
  image = pattern3()
  fake, dev = spi(frame3_packets(image))
  with Lepton3x(dev) as lepton:
    data, frame_id = lepton.capture()
  assert data.shape == (120, 160, 1)
  assert np.array_equal(data[:, :, 0], image)
  assert frame_id == image.sum()
  assert fake.packets == []

def test_lepton3_capture_fills_given_buffer(spi):
  image = pattern3()
  fake, dev = spi(frame3_packets(image))
  buf = np.zeros((120, 160, 1), dtype=np.uint16)
  with Lepton3x(dev) as lepton:
    data, _ = lepton.capture(buf)
  assert data is buf
  assert np.array_equal(buf[:, :, 0], image)

def test_lepton3_capture_waits_for_segment_1(spi, monkeypatch):
  sleeps = []
  monkeypatch.setattr(lepton_module.time, "sleep", sleeps.append)
  image = pattern3()
  earlier = np.zeros((120, 160), dtype=np.uint16)
  fake, dev = spi(segment_packets(earlier, 3) + segment_packets(earlier, 4) + frame3_packets(image))
  with Lepton3x(dev) as lepton:
    data, _ = lepton.capture()
  assert sleeps == []
  assert np.array_equal(data[:, :, 0], image)
  assert fake.packets == []

def test_lepton3_capture_retries_garbage_segment(spi, monkeypatch):
  sleeps = []
  monkeypatch.setattr(lepton_module.time, "sleep", sleeps.append)
  image = pattern3()
  garbage = segment_packets(np.zeros((120, 160), dtype=np.uint16), 1, row20_id=0x0123)
  fake, dev = spi(garbage + frame3_packets(image))
  with Lepton3x(dev) as lepton:
    data, _ = lepton.capture()
  assert sleeps == [0.185]
  assert np.array_equal(data[:, :, 0], image)
  assert fake.packets == []

def test_lepton3_capture_rejects_small_buffer(spi):
  fake, dev = spi([])
  with Lepton3x(dev) as lepton:
    with pytest.raises(Exception, match="not large enough"):
      lepton.capture(np.zeros((60, 80, 1), dtype=np.uint16))

def test_lepton3_is_lepton3x():
  from pylepton import Lepton3
  assert Lepton3 is Lepton3x

def test_lepton3_old_import_path():
  from pylepton.Lepton3 import Lepton3
  assert Lepton3 is Lepton3x

def test_capture_command_defaults_to_lepton3(spi):
  from pylepton.cli.capture import capture
  fake, dev = spi(frame3_packets(pattern3()))
  image = capture(device=dev)
  assert image.shape == (120, 160, 1)
  assert image.dtype == np.uint8
  assert fake.packets == []

def test_capture_command_lepton2(spi):
  from pylepton.cli.capture import capture
  fake, dev = spi(frame_packets(pattern()))
  image = capture(device=dev, lepton2=True)
  assert image.shape == (60, 80, 1)
  assert image.dtype == np.uint8
  assert fake.packets == []

@pytest.mark.parametrize("args, packets, shape", [
  ([], lambda: frame3_packets(pattern3()), (120, 160)),
  (["--lepton2"], lambda: frame_packets(pattern()), (60, 80)),
])
def test_capture_program_frame_size(spi, monkeypatch, tmp_path, args, packets, shape):
  import cv2
  from pylepton.cli import capture
  fake, dev = spi(packets())
  out = tmp_path / "out.png"
  monkeypatch.setattr("sys.argv", ["pylepton_capture", "-d", dev] + args + [str(out)])
  capture.main()
  assert cv2.imread(str(out), cv2.IMREAD_GRAYSCALE).shape == shape

@pytest.mark.parametrize("args, lepton2", [([], False), (["--lepton2"], True)])
def test_overlay_program_passes_lepton2(monkeypatch, args, lepton2):
  from pylepton.cli import overlay
  calls = []
  monkeypatch.setattr(overlay, "overlay", lambda **kwargs: calls.append(kwargs))
  monkeypatch.setattr("sys.argv", ["pylepton_overlay"] + args)
  overlay.main()
  assert calls[0]["lepton2"] is lepton2
