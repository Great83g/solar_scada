"""Render the invitation locally as a PNG, including the four-module quiet zone."""
import base64
from struct import pack
import zlib

try:
    from . import _qrencoder as qr  # pure-Python encoder bundled in the offline installer
except ImportError:
    from reportlab.graphics.barcode import qrencoder as qr


def png_data(text):
    code = qr.QRCode(None, qr.QRErrorCorrectLevel.M)
    code.addData(qr.QR8bitByte(text.encode("ascii")))
    code.make()
    scale = 6
    width = (code.moduleCount + 8) * scale
    white = b"\0" + b"\xff" * width
    scanlines = [white * (4 * scale)]
    border = b"\xff" * (4 * scale)
    for row in code.modules:
        dots = b"".join((b"\0" if dark else b"\xff") * scale for dark in row)
        scanlines.append((b"\0" + border + dots + border) * scale)
    scanlines.append(white * (4 * scale))

    def chunk(kind, data):
        return pack(">I", len(data)) + kind + data + pack(">I", zlib.crc32(kind + data))

    header = pack(">IIBBBBB", width, width, 8, 0, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(b"".join(scanlines))) + chunk(b"IEND", b"")
    return "data:image/png;base64," + base64.b64encode(png).decode("ascii")
