# pylepton

A pure Python library for capturing images from a FLIR Lepton over SPI (for example, on a Raspberry Pi).

## Related repositories

- [LeptonModule](https://github.com/groupgets/LeptonModule): C and C++ examples for reading a FLIR Lepton over SPI on a Raspberry Pi, and breakout board hardware files.
- [PureThermal-UVC-Capture](https://github.com/groupgets/PureThermal-UVC-Capture): examples for capturing from a PureThermal board over USB in your own code, on Linux, Windows and macOS.
- [GetThermal](https://github.com/groupgets/GetThermal): thermal camera viewer application for PureThermal boards over USB.

## Requirements

- A Linux computer with the spidev driver and an SPI device (`/dev/spidev*`), such as a Raspberry Pi with the SPI interface enabled. To enable SPI and wire the breakout board on a Raspberry Pi, see [Raspberry Pi setup](https://github.com/groupgets/LeptonModule/blob/master/docs/raspberry-pi-setup.md) in LeptonModule.
- A FLIR Lepton on a breakout board wired to the computer's SPI pins, such as the PureThermal Breakout Board. The library and the example programs use a Lepton 3.x (160x120) by default and also support a Lepton 2.x (80x60).
- Python 3.9 or later.

## Install pylepton

You need `git` and Python's `venv` module. On Raspberry Pi OS and other Debian-based systems, if they are not installed yet:

    $ sudo apt update
    $ sudo apt install git python3-venv

Clone this repository and install it, ideally inside a virtual environment:

    $ git clone https://github.com/groupgets/pylepton.git
    $ cd pylepton
    $ python3 -m venv ~/pylepton-venv
    $ source ~/pylepton-venv/bin/activate
    $ pip install .

This installs the `numpy` and `opencv-python` dependencies and the `pylepton_capture` and `pylepton_overlay` commands. In a new terminal, run `source ~/pylepton-venv/bin/activate` again before using them.

## Example usage

    import numpy as np
    import cv2
    from pylepton import Lepton3x

    with Lepton3x() as l:
      a,_ = l.capture()
    cv2.normalize(a, a, 0, 65535, cv2.NORM_MINMAX) # extend contrast
    np.right_shift(a, 8, a) # fit data into 8 bits
    cv2.imwrite("output.jpg", np.uint8(a)) # write it!

`capture()` returns the raw 16-bit sensor values as a `(120,160,1)` `numpy.uint16` array, plus a frame ID (the sum of all pixels; the same sum twice in a row is most likely a repeated frame). The example stretches the contrast because the raw range tends to be narrow.

- **Lepton 2.x:** use `Lepton2` instead. It returns a `(60,80,1)` array.
- **Another SPI device:** pass it to the constructor, for example `Lepton3x("/dev/spidev0.1")`. The default is `/dev/spidev0.0`.
- **Errors:** opening the SPI device raises `OSError` (including `FileNotFoundError` and `PermissionError`). `capture()` raises `LeptonCaptureError` after `max_retries` failed tries (default 20) or after `timeout` seconds (default 5.0). Pass `None` to turn either limit off.

The older names `Lepton3` and `Lepton` still work for `Lepton3x` and `Lepton2`.

### Temperatures in °C

On a Lepton 2.5 or 3.5 at its factory defaults, each raw value is a temperature in hundredths of a kelvin. Convert before any contrast stretching: `celsius = a.astype(np.float64) / 100 - 273.15`. pylepton does not read or change the camera's settings, so see [Radiometry and FFC](https://github.com/groupgets/LeptonModule/blob/master/docs/radiometry-and-ffc.md) for when this holds.

## Example programs

Both programs use a Lepton 3.x by default. Pass `--lepton2` for a Lepton 2.x, and `-d` for another SPI device. `pylepton_capture` prints SPI and capture errors without a traceback and exits with status 1.

### pylepton_capture

Saves one frame as an image file. The image is contrast-stretched to 8 bits, so its pixel values are not temperatures. The file format comes from the output file name's extension (for example `output.jpg` or `output.png`): any format OpenCV can write works.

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

### pylepton_overlay

Meant to show the Lepton image as an overlay on the preview of a Raspberry Pi camera module. As written it does not run on Python 3: it calls `numpy.getbuffer`, which Python 3 NumPy does not have. It also needs the `picamera` Python package, which needs the legacy Raspberry Pi camera stack. On Raspberry Pi OS bookworm (Debian 12), apt had no `python-picamera` or `python3-picamera` package in our tests, so picamera was not installed and `pylepton_overlay` was not run. Without picamera, `pylepton_overlay` exits with a message saying so.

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

The default opacity is 128. `-a 255` asks for a fully opaque Lepton overlay (untested):

    $ pylepton_overlay -a 255

## Documentation

- [Raspberry Pi setup](https://github.com/groupgets/LeptonModule/blob/master/docs/raspberry-pi-setup.md): enabling SPI, SPI device permissions, wiring the breakout board, and choosing the SPI device.
- [Radiometry and FFC](https://github.com/groupgets/LeptonModule/blob/master/docs/radiometry-and-ffc.md): reading temperatures from a Lepton 2.5 or 3.5, flat field correction (FFC) and the shutter.
- [Compatibility and troubleshooting](https://github.com/groupgets/LeptonModule/blob/master/docs/troubleshooting.md): which GroupGets Lepton repository fits your hardware, and common problems over SPI and over USB.
- [Tested hardware](https://github.com/groupgets/LeptonModule/blob/master/docs/tested-hardware.md#pylepton): the Raspberry Pi models, operating systems and Lepton models pylepton was run on.

## Troubleshooting

For hardware and setup problems, see the shared [compatibility and troubleshooting guide](https://github.com/groupgets/LeptonModule/blob/master/docs/troubleshooting.md).

## License

This repository is released under the MIT License, see [`LICENSE`](LICENSE).

Important Note
============
GroupGets does not provide coding, firmware, or software support of any kind and will not respond to related requests. All software and firmware provided by GroupGets are offered solely as examples or potential starting points. These repositories may be outdated and are not guaranteed to function as intended.

We do not accept returns or offer replacements due to issues related to software, firmware, or code compatibility.

The software is provided "AS IS", without warranty of any kind, express or implied, including but not limited to the warranties of merchantability, fitness for a particular purpose and non-infringement. In no event shall the authors or copyright holders be liable for any claim, damages, or other liability, whether in an action of contract, tort, or otherwise, arising from, out of, or in connection with the software or the use or other dealings in the software.
