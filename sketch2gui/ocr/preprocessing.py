"""Image preparation shared by the editor and OCR benchmark."""
from PIL import Image, ImageOps


def crop_and_pad(image: Image.Image) -> Image.Image:
    rgb = image.convert("RGB")
    gray = ImageOps.grayscale(rgb)
    bounds = gray.point(lambda value: 255 if value < 245 else 0).getbbox()
    if bounds is None:
        return rgb

    cropped = rgb.crop(bounds)
    width, height = cropped.size
    pad_x = max(10, round(height * 0.40))
    pad_y = max(10, round(height * 0.15))
    padded = Image.new("RGB", (width + 2 * pad_x, height + 2 * pad_y), "white")
    padded.paste(cropped, (pad_x, pad_y))
    return padded


def fit_height(image: Image.Image, height: int) -> Image.Image:
    width = max(1, round(image.width * height / image.height))
    return image.resize((width, height), Image.Resampling.LANCZOS)
