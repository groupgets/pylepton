import ctypes
import errno
import importlib
import os
import struct

import numpy as np
import pytest

from pylepton import Lepton, Lepton2, Lepton3x, LeptonCaptureError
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

def padded(length, align=128):
  return -(-length // align) * align

class FakeSpi:
  # bufsiz mimics spidev_message(), which rounds each transfer up to
  # ARCH_DMA_MINALIGN (128 on arm64) and fails with EMSGSIZE above bufsiz.
  def __init__(self, packets, bufsiz=None):
    self.packets = list(packets)
    self.bufsiz = bufsiz
    self.transfers = 0
    self.speed_writes = []
    self.batches = []

  def ioctl(self, fd, request, arg, mutate=False):
    if request == lepton_module.SPI_IOC_WR_MAX_SPEED_HZ:
      self.speed_writes.append(struct.unpack("=I", arg)[0])
    if request & ~(_IOC_SIZEMASK << _IOC_SIZESHIFT) != SPI_MESSAGE_0:
      return arg
    count = ((request >> _IOC_SIZESHIFT) & _IOC_SIZEMASK) // XFER.size
    self.batches.append(count)
    if self.bufsiz is not None and count * padded(PACKET_BYTES) > self.bufsiz:
      raise OSError(errno.EMSGSIZE, "Message too long")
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
  monkeypatch.setattr(lepton_module, "SPIDEV_BUFSIZ_PATH", str(tmp_path / "no-bufsiz"))
  def install(packets, bufsiz=None):
    fake = FakeSpi(packets, bufsiz)
    monkeypatch.setattr(lepton_module, "ioctl", fake.ioctl)
    monkeypatch.setattr(lepton_module, "_is_char_device", lambda fd: True)
    dev = tmp_path / "spidev"
    dev.touch()
    return fake, str(dev)
  return install

def test_capture_returns_frame(spi):
  image = pattern()
  fake, dev = spi(frame_packets(image))
  with Lepton2(dev) as lepton:
    data, frame_id = lepton.capture()
  assert data.shape == (60, 80, 1)
  assert np.array_equal(data[:, :, 0], image)
  assert frame_id == image.sum()
  assert fake.packets == []

def test_capture_skips_discard_packets(spi):
  image = pattern()
  discard = packet(DISCARD, [0xFFFF] * 80)
  fake, dev = spi([discard, discard] + frame_packets(image))
  with Lepton2(dev) as lepton:
    data, _ = lepton.capture()
  assert np.array_equal(data[:, :, 0], image)
  assert fake.transfers == 62

class FakeClock:
  # Stands in for time.monotonic and time.sleep so timeouts run instantly.
  def __init__(self, monkeypatch, step=0.0):
    self.now = 0.0
    self.step = step
    self.sleeps = []
    monkeypatch.setattr(lepton_module, "_now", self.monotonic)
    monkeypatch.setattr(lepton_module.time, "sleep", self.sleep)

  def monotonic(self):
    self.now += self.step
    return self.now

  def sleep(self, seconds):
    self.sleeps.append(seconds)
    self.now += seconds

def garbage_frame():
  return frame_packets(np.zeros((60, 80), dtype=np.uint16), row20_id=0x0123)

def test_capture_gives_up_after_max_retries(spi, monkeypatch):
  clock = FakeClock(monkeypatch)
  fake, dev = spi(garbage_frame() * 4 + frame_packets(pattern()))
  with Lepton2(dev) as lepton:
    with pytest.raises(LeptonCaptureError, match="no valid frame from .*spidev after 3 retries"):
      lepton.capture(max_retries=3)
  assert clock.sleeps == [0.185] * 3
  assert len(fake.packets) == 60

def test_capture_default_retry_limit(spi, monkeypatch):
  clock = FakeClock(monkeypatch)
  fake, dev = spi(garbage_frame() * 21)
  with Lepton2(dev) as lepton:
    with pytest.raises(LeptonCaptureError, match="after 20 retries"):
      lepton.capture()
  assert clock.sleeps == [0.185] * 20
  assert fake.packets == []

def test_capture_times_out_on_discard_packets(spi, monkeypatch):
  FakeClock(monkeypatch, step=0.5)
  discard = packet(DISCARD, [0xFFFF] * 80)
  fake, dev = spi([discard] * 100)
  with Lepton2(dev) as lepton:
    with pytest.raises(LeptonCaptureError, match="timed out"):
      lepton.capture(timeout=5.0)
  assert 0 < fake.transfers < 15

def test_capture_times_out_on_garbage_frames(spi, monkeypatch):
  clock = FakeClock(monkeypatch)
  fake, dev = spi(garbage_frame() * 40)
  with Lepton2(dev) as lepton:
    with pytest.raises(LeptonCaptureError, match="timed out"):
      lepton.capture(max_retries=None, timeout=1.0)
  assert len(clock.sleeps) == 6

def test_capture_retries_garbage_frame(spi, monkeypatch):
  sleeps = []
  monkeypatch.setattr(lepton_module.time, "sleep", sleeps.append)
  image = pattern()
  garbage = frame_packets(np.zeros((60, 80), dtype=np.uint16), row20_id=0x0123)
  fake, dev = spi(garbage + frame_packets(image))
  with Lepton2(dev) as lepton:
    data, _ = lepton.capture()
  assert sleeps == [0.185]
  assert np.array_equal(data[:, :, 0], image)
  assert fake.packets == []

@pytest.mark.parametrize("cls", [Lepton2, Lepton3x])
def test_speed_override_is_used(spi, cls):
  class Slower(cls):
    SPEED = 10000000
  fake, dev = spi([])
  with Slower(dev) as lepton:
    transfers = len(lepton._xmit_buf) // XFER.size
    speeds = {XFER.unpack_from(lepton._xmit_buf, i * XFER.size)[3] for i in range(transfers)}
  assert fake.speed_writes == [10000000]
  assert speeds == {10000000}

def test_lepton_is_lepton2():
  assert Lepton is Lepton2

def test_lepton3_is_lepton3x():
  from pylepton import Lepton3
  assert Lepton3 is Lepton3x

def test_lepton3_old_import_path():
  from pylepton.Lepton3 import Lepton3
  assert Lepton3 is Lepton3x

def test_lepton2_and_lepton3_share_only_the_base():
  assert not issubclass(Lepton3x, Lepton2)
  assert issubclass(Lepton2, lepton_module.LeptonCore)
  assert issubclass(Lepton3x, lepton_module.LeptonCore)

def test_capture_segment_is_inherited():
  assert Lepton.capture_segment is lepton_module.LeptonCore.capture_segment
  assert Lepton2.capture_segment is lepton_module.LeptonCore.capture_segment

@pytest.mark.parametrize("cls, packets, capture_shape", [
  (Lepton2, 60, (60, 82, 1)),
  (Lepton3x, 240, (240, 82)),
])
def test_buffers_allocated_once(monkeypatch, cls, packets, capture_shape):
  zeros = np.zeros
  shapes = []
  def counting_zeros(shape, *args, **kwargs):
    shapes.append(shape)
    return zeros(shape, *args, **kwargs)
  monkeypatch.setattr(np, "zeros", counting_zeros)
  lepton = cls("/dev/spidev0.0")
  monkeypatch.undo()
  assert len(shapes) == 3
  assert lepton._capture_buf.shape == capture_shape
  assert len(lepton._xmit_buf) == packets * XFER.size
  rx_bufs = [XFER.unpack_from(lepton._xmit_buf, i * XFER.size)[1] for i in range(packets)]
  assert rx_bufs == [lepton._capture_buf.ctypes.data + PACKET_BYTES * i for i in range(packets)]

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

def test_lepton3_garbage_message_only_in_debug(spi, monkeypatch, capsys):
  FakeClock(monkeypatch)
  image = pattern3()
  garbage = segment_packets(np.zeros((120, 160), dtype=np.uint16), 1, row20_id=0x0123)
  fake, dev = spi(garbage + frame3_packets(image) + garbage + frame3_packets(image))
  with Lepton3x(dev) as lepton:
    lepton.capture()
    assert capsys.readouterr().out == ""
    lepton.capture(debug_print=True)
  assert "Garbage frame number resetting..." in capsys.readouterr().out

def test_lepton3_rejects_out_of_order_segment(spi, monkeypatch):
  clock = FakeClock(monkeypatch)
  image = pattern3()
  earlier = pattern3()[::-1].copy()
  skipped = segment_packets(earlier, 1) + segment_packets(earlier, 3)
  fake, dev = spi(skipped + frame3_packets(image))
  with Lepton3x(dev) as lepton:
    data, _ = lepton.capture()
  assert np.array_equal(data[:, :, 0], image)
  assert clock.sleeps == []
  assert fake.packets == []

@pytest.mark.parametrize("bad", [2, 3, 4])
def test_lepton3_resets_on_garbage_later_segment(spi, monkeypatch, bad):
  clock = FakeClock(monkeypatch)
  image = pattern3()
  zeros = np.zeros((120, 160), dtype=np.uint16)
  partial = [p for s in range(1, bad) for p in segment_packets(zeros, s)]
  partial += segment_packets(zeros, bad, row20_id=0x0123)
  fake, dev = spi(partial + frame3_packets(image))
  with Lepton3x(dev) as lepton:
    data, _ = lepton.capture()
  assert np.array_equal(data[:, :, 0], image)
  assert clock.sleeps == [0.185]
  assert fake.packets == []

def test_lepton3_gives_up_on_repeated_out_of_order_segments(spi, monkeypatch):
  FakeClock(monkeypatch)
  zeros = np.zeros((120, 160), dtype=np.uint16)
  repeated = segment_packets(zeros, 1) + segment_packets(zeros, 1)
  fake, dev = spi(repeated * 3)
  with Lepton3x(dev) as lepton:
    with pytest.raises(LeptonCaptureError, match="after 2 retries"):
      lepton.capture(max_retries=2)
  assert fake.packets == []

def test_lepton3_gives_up_after_default_retries(spi, monkeypatch):
  clock = FakeClock(monkeypatch)
  garbage = segment_packets(np.zeros((120, 160), dtype=np.uint16), 1, row20_id=0x0123)
  fake, dev = spi(garbage * 21)
  with Lepton3x(dev) as lepton:
    with pytest.raises(LeptonCaptureError, match="after 20 retries"):
      lepton.capture()
  assert clock.sleeps == [0.185] * 20

def test_lepton3_times_out_waiting_for_segment_1(spi, monkeypatch):
  FakeClock(monkeypatch, step=0.5)
  zeros = np.zeros((120, 160), dtype=np.uint16)
  fake, dev = spi(segment_packets(zeros, 2) * 50)
  with Lepton3x(dev) as lepton:
    with pytest.raises(LeptonCaptureError, match="timed out"):
      lepton.capture(timeout=5.0)
  assert len(fake.packets) > 0

def test_lepton3_capture_rejects_small_buffer(spi):
  fake, dev = spi([])
  with Lepton3x(dev) as lepton:
    with pytest.raises(Exception, match="not large enough"):
      lepton.capture(np.zeros((60, 80, 1), dtype=np.uint16))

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

def test_missing_device_is_named_and_not_created(tmp_path):
  dev = tmp_path / "spidev0.1"
  with pytest.raises(FileNotFoundError, match="SPI device .*spidev0.1 not found. Enable the SPI interface"):
    with Lepton(str(dev)):
      pass
  assert not dev.exists()

@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root can open any file")
def test_unreadable_device_says_permission(spi, monkeypatch):
  fake, dev = spi([])
  os.chmod(dev, 0)
  with pytest.raises(PermissionError, match="no permission to open SPI device .*spidev"):
    with Lepton2(dev):
      pass

def test_regular_file_is_not_a_device(spi, monkeypatch):
  fake, dev = spi([])
  monkeypatch.setattr(lepton_module, "_is_char_device", lambda fd: lepton_module.stat.S_ISCHR(os.fstat(fd).st_mode))
  with pytest.raises(OSError, match="is not a device node"):
    with Lepton2(dev):
      pass

def test_device_that_rejects_spi_setup(spi, monkeypatch):
  fake, dev = spi([])
  def not_spi(fd, request, arg, mutate=False):
    raise OSError(errno.ENOTTY, "Inappropriate ioctl for device")
  monkeypatch.setattr(lepton_module, "ioctl", not_spi)
  with pytest.raises(OSError, match="did not accept SPI setup commands") as info:
    with Lepton2(dev):
      pass
  assert info.value.errno == errno.ENOTTY

@pytest.mark.parametrize("bufsiz, limit", [(None, 16), ("4096\n", 16), ("65536\n", 59), ("2048\n", 8)])
def test_message_limit_follows_spidev_bufsiz(spi, monkeypatch, tmp_path, bufsiz, limit):
  if bufsiz is not None:
    path = tmp_path / "bufsiz"
    path.write_text(bufsiz)
    monkeypatch.setattr(lepton_module, "SPIDEV_BUFSIZ_PATH", str(path))
  image = pattern()
  fake, dev = spi(frame_packets(image), bufsiz=int(bufsiz) if bufsiz else 4096)
  with Lepton2(dev) as lepton:
    data, _ = lepton.capture()
  assert max(fake.batches) == limit
  assert np.array_equal(data[:, :, 0], image)

def test_message_too_long_falls_back_to_smaller_batches(spi):
  class Old(Lepton2):
    SPIDEV_MESSAGE_LIMIT = 24
  image = pattern()
  fake, dev = spi(frame_packets(image) + frame_packets(image), bufsiz=4096)
  with Old(dev) as lepton:
    data, _ = lepton.capture()
    assert np.array_equal(data[:, :, 0], image)
    assert fake.batches == [1, 24, 12, 12, 12, 12, 11]
    fake.batches = []
    data, _ = lepton.capture()
  assert fake.batches == [1, 12, 12, 12, 12, 11]
  assert np.array_equal(data[:, :, 0], image)
  assert fake.packets == []

def test_other_spi_errors_are_not_retried(spi, monkeypatch):
  fake, dev = spi(frame_packets(pattern()))
  def broken(fd, request, arg, mutate=False):
    if request & ~(_IOC_SIZEMASK << _IOC_SIZESHIFT) == SPI_MESSAGE_0 and fake.batches:
      fake.batches.append("EIO")
      raise OSError(errno.EIO, "Input/output error")
    return fake.ioctl(fd, request, arg, mutate)
  monkeypatch.setattr(lepton_module, "ioctl", broken)
  with Lepton2(dev) as lepton:
    with pytest.raises(OSError) as info:
      lepton.capture()
  assert info.value.errno == errno.EIO
  assert fake.batches == [1, "EIO"]

def test_lepton3_uses_its_own_message_limit(spi):
  class Small(Lepton3x):
    SPIDEV_MESSAGE_LIMIT = 10
  image = pattern3()
  fake, dev = spi(frame3_packets(image))
  with Small(dev) as lepton:
    data, _ = lepton.capture()
  assert fake.batches == [1, 10, 10, 10, 10, 10, 9] * 4
  assert np.array_equal(data[:, :, 0], image)

def run_main(module, monkeypatch, *args):
  monkeypatch.setattr("sys.argv", [module.__name__] + list(args))
  with pytest.raises(SystemExit) as info:
    module.main()
  return str(info.value.code)

def test_capture_command_reports_missing_device(monkeypatch, tmp_path):
  from pylepton.cli import capture
  dev = tmp_path / "spidev0.1"
  message = run_main(capture, monkeypatch, "-d", str(dev), str(tmp_path / "out.png"))
  assert message.startswith("pylepton_capture: ")
  assert "SPI device {0} not found".format(dev) in message
  assert "--device" in message
  assert not (tmp_path / "out.png").exists()

@pytest.mark.parametrize("args", [[], ["--lepton2"]])
def test_capture_command_reports_capture_failure(spi, monkeypatch, tmp_path, args):
  from pylepton.cli import capture
  FakeClock(monkeypatch)
  fake, dev = spi(garbage_frame() * 21)
  message = run_main(capture, monkeypatch, "-d", dev, *args, str(tmp_path / "out.png"))
  assert message == "pylepton_capture: no valid frame from {0} after 20 retries. Check the wiring and the SPI device".format(dev)

def test_overlay_command_reports_missing_device(monkeypatch, tmp_path):
  import sys
  import types
  from pylepton.cli import overlay
  class PiCamera:
    def __enter__(self):
      return self
    def __exit__(self, *exc):
      return False
    def start_preview(self):
      pass
    def add_overlay(self, *args, **kwargs):
      return object()
    def remove_overlay(self, o):
      self.removed = True
  monkeypatch.setitem(sys.modules, "picamera", types.SimpleNamespace(PiCamera=PiCamera))
  monkeypatch.setattr(np, "getbuffer", bytes, raising=False)
  monkeypatch.setattr(overlay.time, "sleep", lambda s: None)
  dev = tmp_path / "spidev0.1"
  message = run_main(overlay, monkeypatch, "-d", str(dev))
  assert message.startswith("pylepton_overlay: ")
  assert "SPI device {0} not found".format(dev) in message
