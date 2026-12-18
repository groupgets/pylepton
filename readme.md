# pylepton (this software no longer works)

Quick and dirty pure python library for capturing images from the Lepton over SPI (for example, on a Raspberry PI).

Requires Python 3.9 or later. Install from a clone of this repository, ideally inside a virtual environment:

    $ python3 -m venv ~/pylepton-venv
    $ source ~/pylepton-venv/bin/activate
    $ pip install .

This installs the `numpy` and `opencv-python` dependencies and the `pylepton_capture` and `pylepton_overlay` commands.

## Example usage

For a Lepton 3.x, use `Lepton3x`. Its `capture()` returns a `(120,160,1)` array:

    import numpy as np
    import cv2
    from pylepton import Lepton3x

    with Lepton3x() as l:
      a,_ = l.capture()
    cv2.normalize(a, a, 0, 65535, cv2.NORM_MINMAX) # extend contrast
    np.right_shift(a, 8, a) # fit data into 8 bits
    cv2.imwrite("output.jpg", np.uint8(a)) # write it!

Image data from `capture()` is raw, non-normalized 16-bit words from the sensor. Here we stretch the contrast since the range tends to be narrow.

`capture()` also returns a frame ID, currently the sum of all pixels. Compare it between calls to skip a frame whose sum matches the last one (most likely a repeat), as `pylepton_overlay` does. Ideally this will become a real frame ID from telemetry.

Note also that the `Lepton3x` and `Lepton2` constructors can take as an optional argument the SPI device on which to find the Lepton. If in your system that device is `/dev/spidev0.1`, you can instantiate lepton as such:

    ...
    with Lepton3x("/dev/spidev0.1") as l:
      ...

### Lepton 2.x

For a Lepton 2.x, use `Lepton2` in place of `Lepton3x`. Its `capture()` returns a `(60,80,1)` array:

    from pylepton import Lepton2

    with Lepton2() as l:
      a,_ = l.capture()

`Lepton` still works as another name for `Lepton2`.

Both example programs take a `--lepton2` option for this camera.

### Errors

Entering the `with` block raises `FileNotFoundError`, `PermissionError` or `OSError` when the SPI device can't be opened or set up. Open errors name the device in their message. `capture()` raises `LeptonCaptureError` (`from pylepton import LeptonCaptureError`) when no valid frame arrives after `max_retries` retries (default 20) or within `timeout` seconds (default 5.0). Pass `None` to turn either limit off:

    with Lepton3x() as l:
      a,_ = l.capture(max_retries=None, timeout=10.0)

`pylepton_capture` prints these errors without a traceback and exits with status 1.

## Example programs

Both programs use a Lepton 3.x by default. Pass `--lepton2` for a Lepton 2.x.

### pylepton_overlay

Requires `python-picamera`, a Raspberry PI, and compatible camera such as http://www.adafruit.com/products/1367

    $ sudo apt-get install python-picamera

    $ pylepton_overlay --help
    Usage: pylepton_overlay [options]

    Options:
      -h, --help            show this help message and exit
      -f, --flip-vertical   flip the output images vertically
      -a ALPHA, --alpha=ALPHA
                            set lepton overlay opacity
      -d DEVICE, --device=DEVICE
                            specify the spi device node (might be /dev/spidev0.1
                            on a newer device)
      --lepton2             overlay 80x60 frames from a Lepton 2.x

To get a 100% lepton overlay (note camera installation still required):

    $ pylepton_overlay -a 255

### pylepton_capture

Note that this program will output any image format that opencv knows about, just specify the output file format extension (e.g. `output.jpg` or `output.png`)

    $ pylepton_capture --help
    Usage: pylepton_capture [options] output_file[.format]

    Options:
      -h, --help            show this help message and exit
      -f, --flip-vertical   flip the output image vertically
      -d DEVICE, --device=DEVICE
                            specify the spi device node (might be /dev/spidev0.1
                            on a newer device)
      --lepton2             capture 80x60 frames from a Lepton 2.x

To capture a png file named `output.png`:

    $ pylepton_capture output.png

The same with a Lepton 2.x:

    $ pylepton_capture --lepton2 output.png

Important Note
============
GroupGets does not provide coding, firmware, or software support of any kind and will not respond to related requests. All software and firmware provided by GroupGets are offered solely as examples or potential starting points. These repositories may be outdated and are not guaranteed to function as intended.

We do not accept returns or offer replacements due to issues related to software, firmware, or code compatibility.

The software is provided "AS IS", without warranty of any kind, express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose and non-infringement. In no event shall the authors or copyright holders be liable for any claim, damages, or other liability, whether in an action of contract, tort, or otherwise, arising from, out of, or in connection with the software or the use or other dealings in the software.
