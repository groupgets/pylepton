import sys
import numpy as np
import cv2
from pylepton import Lepton2, Lepton3x
from pylepton.cli import ERRORS, exit_with_error

def capture(flip_v = False, device = "/dev/spidev0.0", lepton2 = False):
  camera_class = Lepton2 if lepton2 else Lepton3x
  with camera_class(device) as l:
    a,_ = l.capture()
  if flip_v:
    cv2.flip(a,0,a)
  cv2.normalize(a, a, 0, 65535, cv2.NORM_MINMAX)
  np.right_shift(a, 8, a)
  return np.uint8(a)

def main():
  from optparse import OptionParser

  usage = "usage: %prog [options] output_file[.format]"
  parser = OptionParser(usage=usage)

  parser.add_option("-f", "--flip-vertical",
                    action="store_true", dest="flip_v", default=False,
                    help="flip the output image vertically")

  parser.add_option("-d", "--device",
                    dest="device", default="/dev/spidev0.0",
                    help="specify the spi device node (might be /dev/spidev0.1 on a newer device)")

  parser.add_option("--lepton2",
                    action="store_true", dest="lepton2", default=False,
                    help="capture 80x60 frames from a Lepton 2.x")

  (options, args) = parser.parse_args()

  if len(args) < 1:
    print("You must specify an output filename")
    sys.exit(1)

  try:
    image = capture(flip_v = options.flip_v, device = options.device, lepton2 = options.lepton2)
  except ERRORS as e:
    exit_with_error("pylepton_capture", e)
  cv2.imwrite(args[0], image)

if __name__ == '__main__':
  main()
