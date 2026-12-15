#!/usr/bin/env python

import errno
import numpy as np
import os
import stat
import struct
import time

# relative imports in Python3 must be explicit
from .ioctl_numbers import _IOR, _IOW
from fcntl import ioctl

SPI_IOC_MAGIC   = ord("k")

SPI_IOC_RD_MODE          = _IOR(SPI_IOC_MAGIC, 1, "=B")
SPI_IOC_WR_MODE          = _IOW(SPI_IOC_MAGIC, 1, "=B")

SPI_IOC_RD_LSB_FIRST     = _IOR(SPI_IOC_MAGIC, 2, "=B")
SPI_IOC_WR_LSB_FIRST     = _IOW(SPI_IOC_MAGIC, 2, "=B")

SPI_IOC_RD_BITS_PER_WORD = _IOR(SPI_IOC_MAGIC, 3, "=B")
SPI_IOC_WR_BITS_PER_WORD = _IOW(SPI_IOC_MAGIC, 3, "=B")

SPI_IOC_RD_MAX_SPEED_HZ  = _IOR(SPI_IOC_MAGIC, 4, "=I")
SPI_IOC_WR_MAX_SPEED_HZ  = _IOW(SPI_IOC_MAGIC, 4, "=I")

SPI_CPHA   = 0x01                 # /* clock phase */
SPI_CPOL   = 0x02                 # /* clock polarity */
SPI_MODE_0 = (0|0)                # /* (original MicroWire) */
SPI_MODE_1 = (0|SPI_CPHA)
SPI_MODE_2 = (SPI_CPOL|0)
SPI_MODE_3 = (SPI_CPOL|SPI_CPHA)

class LeptonCaptureError(Exception):
  """capture() found no valid frame within its retry limit or timeout."""

def _now():
  return time.monotonic()

def _deadline(timeout):
  return None if timeout is None else _now() + timeout

def _check_deadline(deadline):
  if deadline is not None and _now() > deadline:
    raise LeptonCaptureError("timed out waiting for a valid frame from the Lepton. "
                             "Check the wiring and the SPI device")

SPIDEV_BUFSIZ_PATH = "/sys/module/spidev/parameters/bufsiz"
SPIDEV_DEFAULT_BUFSIZ = 4096

# spidev_message() in the kernel's drivers/spi/spidev.c rounds each transfer
# up to ARCH_DMA_MINALIGN before adding it to the total it checks against
# bufsiz, and fails the ioctl with EMSGSIZE (errno 90) when the total is
# larger. ARCH_DMA_MINALIGN is 128 on arm64, so a 164-byte VoSPI packet
# takes 256 bytes and the default 4096-byte buffer fits 16 per ioctl, not
# 24. 128 is used here as the worst case; capture_segment() also halves the
# batch if the kernel still answers EMSGSIZE.
SPIDEV_TRANSFER_ALIGN = 128

def _spidev_bufsiz():
  try:
    with open(SPIDEV_BUFSIZ_PATH) as f:
      return int(f.read())
  except (OSError, ValueError):
    return SPIDEV_DEFAULT_BUFSIZ

def _default_message_limit(transfer_bytes, transfers):
  padded = -(-transfer_bytes // SPIDEV_TRANSFER_ALIGN) * SPIDEV_TRANSFER_ALIGN
  return max(1, min(transfers, _spidev_bufsiz() // padded))

def _is_char_device(fd):
  return stat.S_ISCHR(os.fstat(fd).st_mode)

def _open_spi_device(path):
  """Open an spidev node for reading and writing without creating it.

  Raises FileNotFoundError, PermissionError or OSError with a message that
  names the device and says what to check.
  """
  try:
    fd = os.open(path, os.O_RDWR)
  except FileNotFoundError as e:
    raise FileNotFoundError(e.errno,
      "SPI device {0} not found. Enable the SPI interface and check that the "
      "device path matches the chip select the Lepton is wired to".format(path)) from e
  except PermissionError as e:
    raise PermissionError(e.errno,
      "no permission to open SPI device {0}. Check that your user can read "
      "and write it".format(path)) from e
  handle = open(fd, "r+b", buffering=0)
  if not _is_char_device(fd):
    handle.close()
    raise OSError(errno.ENOTTY,
      "{0} is not a device node, so the SPI interface is probably not enabled. "
      "If it is a regular file left from an earlier run, remove it, then "
      "enable the SPI interface".format(path))
  return handle

class LeptonCore(object):
  """SPI communication shared by the FLIR Lepton classes, Lepton2 and Lepton3x.

  Args:
    spi_dev (str): Location of SPI device node. Default '/dev/spidev0.0'.
  """

  ROWS = 60
  COLS = 80
  VOSPI_FRAME_SIZE = COLS + 2
  VOSPI_FRAME_SIZE_BYTES = VOSPI_FRAME_SIZE * 2
  MODE = SPI_MODE_3
  BITS = 8
  SPEED = 18000000
  # Transfers per SPI ioctl. None derives it from the spidev bufsiz module
  # parameter; set an int on a subclass or instance to override.
  SPIDEV_MESSAGE_LIMIT = None
  # 60-packet segments per frame. The transmit and capture buffers hold one
  # frame.
  SEGMENTS = 1

  def __init__(self, spi_dev = "/dev/spidev0.0"):
    self._spi_dev = spi_dev
    self._txbuf = np.zeros(LeptonCore.VOSPI_FRAME_SIZE, dtype=np.uint16)

    # struct spi_ioc_transfer {
    #   __u64     tx_buf;
    #   __u64     rx_buf;
    #   __u32     len;
    #   __u32     speed_hz;
    #   __u16     delay_usecs;
    #   __u8      bits_per_word;
    #   __u8      cs_change;
    #   __u32     pad;
    # };
    self._xmit_struct = struct.Struct("=QQIIHBBI")
    self._msg_size = self._xmit_struct.size
    self._xmit_buf = np.zeros((self._msg_size * LeptonCore.ROWS * self.SEGMENTS), dtype=np.uint8)
    self._msg = _IOW(SPI_IOC_MAGIC, 0, self._xmit_struct.format)
    self._capture_buf = np.zeros((LeptonCore.ROWS * self.SEGMENTS, LeptonCore.VOSPI_FRAME_SIZE), dtype=np.uint16)
    self._message_limit = self.SPIDEV_MESSAGE_LIMIT or _default_message_limit(LeptonCore.VOSPI_FRAME_SIZE_BYTES, LeptonCore.ROWS - 1)

    for i in range(LeptonCore.ROWS * self.SEGMENTS):
      self._xmit_struct.pack_into(self._xmit_buf, i * self._msg_size,
        self._txbuf.ctypes.data,                                                #   __u64     tx_buf;
        self._capture_buf.ctypes.data + LeptonCore.VOSPI_FRAME_SIZE_BYTES * i,  #   __u64     rx_buf;
        LeptonCore.VOSPI_FRAME_SIZE_BYTES,                                      #   __u32     len;
        self.SPEED,                                                             #   __u32     speed_hz;
        0,                                                                      #   __u16     delay_usecs;
        LeptonCore.BITS,                                                        #   __u8      bits_per_word;
        1,                                                                      #   __u8      cs_change;
        0)                                                                      #   __u32     pad;

  def __enter__(self):
    # Binary mode with buffering disabled. Opening without O_CREAT keeps a
    # missing device from turning into an empty regular file when run as root.
    self._handle = _open_spi_device(self._spi_dev)

    try:
      ioctl(self._handle, SPI_IOC_RD_MODE, struct.pack("=B", LeptonCore.MODE))
      ioctl(self._handle, SPI_IOC_WR_MODE, struct.pack("=B", LeptonCore.MODE))

      ioctl(self._handle, SPI_IOC_RD_BITS_PER_WORD, struct.pack("=B", LeptonCore.BITS))
      ioctl(self._handle, SPI_IOC_WR_BITS_PER_WORD, struct.pack("=B", LeptonCore.BITS))

      ioctl(self._handle, SPI_IOC_RD_MAX_SPEED_HZ, struct.pack("=I", self.SPEED))
      ioctl(self._handle, SPI_IOC_WR_MAX_SPEED_HZ, struct.pack("=I", self.SPEED))
    except OSError as e:
      self._handle.close()
      if e.errno == errno.ENOTTY:
        raise OSError(e.errno,
          "{0} did not accept SPI setup commands. Check that it is an spidev "
          "device node".format(self._spi_dev)) from e
      raise

    return self

  def __exit__(self, type, value, tb):
    self._handle.close()

  @staticmethod
  def capture_segment(handle, xs_buf, xs_size, capture_buf, message_limit=None, deadline=None):
    """Read one 60-packet segment, sending up to message_limit transfers per ioctl.

    Returns the batch size that worked, which is smaller than message_limit
    if the kernel rejected a batch with EMSGSIZE. Raises LeptonCaptureError
    if time.monotonic() passes deadline while waiting for the first packet.
    """
    if message_limit is None:
      message_limit = LeptonCore.SPIDEV_MESSAGE_LIMIT or _default_message_limit(LeptonCore.VOSPI_FRAME_SIZE_BYTES, LeptonCore.ROWS - 1)
    messages = LeptonCore.ROWS

    iow = _IOW(SPI_IOC_MAGIC, 0, xs_size)
    _check_deadline(deadline)
    ioctl(handle, iow, xs_buf, True)

    while (capture_buf[0] & 0x000f) == 0x000f: # byteswapped 0x0f00
      _check_deadline(deadline)
      ioctl(handle, iow, xs_buf, True)

    messages -= 1

    # The batch size comes from the spidev bufsiz module parameter (see
    # SPIDEV_TRANSFER_ALIGN). A larger bufsiz allows bigger batches, up to 59.

    while messages > 0:
      count = min(messages, message_limit)
      iow = _IOW(SPI_IOC_MAGIC, 0, xs_size * count)
      try:
        ret = ioctl(handle, iow, xs_buf[xs_size * (LeptonCore.ROWS - messages):], True)
      except OSError as e:
        # spidev checks the sizes before any transfer starts, so after
        # EMSGSIZE the same packets can be requested again in smaller batches.
        if e.errno != errno.EMSGSIZE or count == 1:
          raise
        message_limit = count // 2
        continue
      if ret < 1:
        raise IOError("can't send {0} spi messages ({1})".format(count, ret))
      messages -= count

    return message_limit

  def _read_segment(self, xs_buf, capture_buf, deadline=None):
    self._message_limit = LeptonCore.capture_segment(self._handle, xs_buf, self._msg_size, capture_buf, self._message_limit, deadline)

  def _count_retry(self, retries, max_retries):
    retries += 1
    if max_retries is not None and retries > max_retries:
      raise LeptonCaptureError("no valid frame from {0} after {1} retries. "
                               "Check the wiring and the SPI device".format(self._spi_dev, max_retries))
    return retries

class Lepton2(LeptonCore):
  """Communication class for an 80x60 FLIR Lepton 2.x module on SPI

  Args:
    spi_dev (str): Location of SPI device node. Default '/dev/spidev0.0'.
  """

  def __init__(self, spi_dev = "/dev/spidev0.0"):
    super(Lepton2, self).__init__(spi_dev)
    # capture() reads the one segment as (60, 82, 1). Setting the shape
    # reuses the buffer the transfers point at instead of copying it.
    self._capture_buf.shape = (Lepton2.ROWS, Lepton2.VOSPI_FRAME_SIZE, 1)

  def capture(self, data_buffer = None, log_time = False, debug_print = False, retry_reset = True,
              max_retries = 20, timeout = 5.0):
    """Capture a frame of data.

    Captures 80x60 uint16 array of non-normalized, raw 16-bit words. Returns that frame and a frame_id (which
    is currently just the sum of all pixels). The Lepton will return multiple, identical frames at a rate of up
    to ~27 Hz, with unique frames at only ~9 Hz, so the frame_id can help you from doing additional work
    processing duplicate frames.

    Args:
      data_buffer (numpy.ndarray): Optional. If specified, should be ``(60,80,1)`` with `dtype`=``numpy.uint16``.
      max_retries (int): Optional. Malformed frames to reset on before giving up. None retries forever.
      timeout (float): Optional. Seconds to wait for a valid frame before giving up. None waits forever.

    Returns:
      tuple consisting of (data_buffer, frame_id)

    Raises:
      LeptonCaptureError: no valid frame within max_retries or timeout.
    """

    start = time.time()

    if data_buffer is None:
      data_buffer = np.ndarray((Lepton2.ROWS, Lepton2.COLS, 1), dtype=np.uint16)
    elif data_buffer.ndim < 2 or data_buffer.shape[0] < Lepton2.ROWS or data_buffer.shape[1] < Lepton2.COLS or data_buffer.itemsize < 2:
      raise Exception("Provided input array not large enough")

    deadline = _deadline(timeout)
    retries = 0
    while True:
      self._read_segment(self._xmit_buf, self._capture_buf[0], deadline)
      if retry_reset and (self._capture_buf[20, 0] & 0xFF0F) != 0x1400: # make sure that this is a well-formed frame, should find line 20 here
        retries = self._count_retry(retries, max_retries)
        # Leave chip select deasserted for at least 185 ms to reset
        if debug_print:
          print("Garbage frame number reset waiting...")
        time.sleep(0.185)
      else:
        break

    self._capture_buf.byteswap(True)
    data_buffer[:,:] = self._capture_buf[:,2:]

    end = time.time()

    if debug_print:
      print("---")
      for i in range(Lepton2.ROWS):
        fid = self._capture_buf[i, 0, 0]
        crc = self._capture_buf[i, 1, 0]
        fnum = fid & 0xFFF
        print("0x{0:04x} 0x{1:04x} : Row {2:2} : crc={1}".format(fid, crc, fnum))
      print("---")

    if log_time:
      print("frame processed int {0}s, {1}hz".format(end-start, 1.0/(end-start)))

    # TODO: turn on telemetry to get real frame id, sum on this array is fast enough though (< 500us)
    return data_buffer, data_buffer.sum()

# Lepton is the original name of the Lepton 2.x class.
Lepton = Lepton2
