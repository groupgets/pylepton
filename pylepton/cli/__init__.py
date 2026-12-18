"""Command line programs installed as console scripts."""

import sys

from pylepton import LeptonCaptureError

ERRORS = (OSError, LeptonCaptureError)

def exit_with_error(prog, error):
  """Print a device or capture error without a traceback and exit with status 1."""
  message = "{0}: {1}".format(prog, error)
  if isinstance(error, OSError):
    message += "\nUse -d/--device to choose the SPI device."
  sys.exit(message)
