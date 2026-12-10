import qrcode
from qrcode.image.svg import SvgPathFillImage


def qr_svg(data: str) -> str:
    code = qrcode.QRCode(border=4, box_size=8)
    code.add_data(data)
    code.make(fit=True)
    image = code.make_image(image_factory=SvgPathFillImage)
    return image.to_string().decode("utf-8")
