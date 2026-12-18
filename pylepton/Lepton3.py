#!/usr/bin/env python

import numpy as np
import time

from .Lepton import LeptonCore, _deadline

class Lepton3x(LeptonCore):
  """Communication class for a 160x120 FLIR Lepton 3.x module on SPI

  Args:
    spi_dev (str): Location of SPI device node. Default '/dev/spidev0.0'.
  """

  SEGMENTS = 4

  @staticmethod
  def _segment_number(packet_id):
    """Segment number from packet 20's ID (not yet byteswapped), or None if packet 20 is not in place."""
    if (packet_id & 0xFF0F) != 0x1400: # make sure that this is a well-formed segment, should find line 20 here
      return None
    return (packet_id & 0x00F0) >> 4

  def capture(self, data_buffer = None, log_time = False, debug_print = False,
              max_retries = 20, timeout = 5.0):
    """Capture a 160x120 frame from a Lepton 3.x as four 60-packet segments.

    Args:
      data_buffer (numpy.ndarray): Optional. If specified, should be ``(120,160,1)`` with `dtype`=``numpy.uint16``.
      max_retries (int): Optional. Malformed or out-of-order segments to resync on before giving up. None retries forever.
      timeout (float): Optional. Seconds to wait for a full frame before giving up. None waits forever.

    Returns:
      tuple consisting of (data_buffer, frame_id)

    Raises:
      LeptonCaptureError: no full frame within max_retries or timeout.
    """

    if data_buffer is None:
      data_buffer = np.ndarray((LeptonCore.ROWS * 2, LeptonCore.COLS * 2), dtype=np.uint16)
    elif data_buffer.ndim < 2 or data_buffer.shape[0] < LeptonCore.ROWS * 2 or data_buffer.shape[1] < LeptonCore.COLS * 2 or data_buffer.itemsize < 2:
      raise Exception("Provided input array not large enough")

    deadline = _deadline(timeout)
    retries = 0
    segment_bytes = self._msg_size * LeptonCore.ROWS

    while True:
      start = time.time()
      self._read_segment(self._xmit_buf[:segment_bytes], self._capture_buf[0], deadline)
      segment = self._segment_number(self._capture_buf[20, 0])
      if segment is None:
        retries = self._count_retry(retries, max_retries)
        if debug_print:
          print("Garbage frame number resetting...")
        # Leave chip select deasserted for at least 185 ms to reset
        time.sleep(0.185)
        continue
      if segment != 1: # wait for segment 1 to start a frame
        continue

      for i in range(1, 4):
        self._read_segment(self._xmit_buf[segment_bytes * i:segment_bytes * (i+1)], self._capture_buf[i*LeptonCore.ROWS], deadline)
        segment = self._segment_number(self._capture_buf[i*LeptonCore.ROWS + 20, 0])
        if segment != i + 1:
          # Missing or out-of-order segment: drop the frame and wait for segment 1 again
          retries = self._count_retry(retries, max_retries)
          if debug_print:
            print("Expected segment {0}, got {1}, resyncing...".format(i + 1, segment))
          if segment is None:
            time.sleep(0.185)
          break
      else:
        break

    end = time.time()
    self._capture_buf.byteswap(True)

    if debug_print:
      print("---")
      for i in range(240):
        fid = self._capture_buf[i, 0]
        crc = self._capture_buf[i, 1]
        fnum = fid & 0xFFF
        if fnum == 20:
          ttt = (fid & 0xF000) >> 12
        else:
          ttt = " "
        # self._capture_buf[i, 0] = fid & 0x0FFF
        # self._capture_buf[i, 1] = 0
        print("0x{0:04x} 0x{1:04x} : TTT={2} #{3:2} : crc={1}".format(fid, crc, ttt, fnum))
      print("---")

    if log_time:
      print("frame processed int {0}s, {1}hz".format(end-start, 1.0/(end-start)))

    data_buffer.shape = (240, 80)
    data_buffer[:,:] = self._capture_buf[:,2:]
    data_buffer.shape = (120, 160, 1)

    # TODO: turn on telemetry to get real frame id, sum on this array is fast enough though (< 500us)
    return data_buffer, data_buffer.sum()

# Lepton3 is the original name of the Lepton 3.x class.
Lepton3 = Lepton3x
