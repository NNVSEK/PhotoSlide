"""Camera RAW photos (.ARW, .CR2, .CR3, .NEF, .DNG, .RAF, .ORF, .RW2 ...) -> PIL image, via rawpy (LibRaw).

Quality modes (setting "raw_quality"):
  fast (default) - use the full-size JPEG preview the camera embeds in the RAW file (instant, camera look);
                   falls back to full development when the preview is missing or small.
  best           - full RAW development (camera white balance, auto brightness).
The original RAW file is never changed.
"""
import io

from PIL import Image

RAW_EXTS = {".arw", ".srf", ".sr2", ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".dng", ".raf", ".orf",
            ".rw2", ".pef", ".srw", ".x3f", ".3fr", ".iiq", ".rwl", ".mrw", ".erf", ".kdc"}
MIN_PREVIEW_PX = 1600   # embedded previews smaller than this get full development instead


def is_raw(name: str) -> bool:
    n = (name or "").lower()
    return any(n.endswith(e) for e in RAW_EXTS)


def _flip(img, flip):
    # LibRaw flip codes: 3 = 180°, 5 = 90° CCW, 6 = 90° CW
    if flip == 3:
        return img.transpose(Image.ROTATE_180)
    if flip == 5:
        return img.transpose(Image.ROTATE_90)
    if flip == 6:
        return img.transpose(Image.ROTATE_270)
    return img


def taken_at(data: bytes):
    """Capture time from TIFF-based RAW EXIF (ARW/NEF/DNG/CR2...). None if not readable (e.g. CR3)."""
    import datetime
    try:
        im = Image.open(io.BytesIO(data))
        exif = im.getexif()
        sub = exif.get_ifd(0x8769) if exif else {}
        raw = sub.get(36867) or sub.get(36868) or exif.get(306)
        if raw:
            return datetime.datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").timestamp()
    except Exception:
        pass
    return None


def to_image(data: bytes, quality: str = "fast"):
    """Returns (PIL RGB image already rotated upright, used_preview_bool)."""
    import rawpy

    with rawpy.imread(io.BytesIO(data)) as r:
        flip = getattr(r.sizes, "flip", 0)
        if quality != "best":
            try:
                th = r.extract_thumb()
                if th.format == rawpy.ThumbFormat.JPEG:
                    img = Image.open(io.BytesIO(th.data))
                    img.load()
                    if max(img.size) >= MIN_PREVIEW_PX:
                        has_orient = (img.getexif() or {}).get(274, 1) not in (None, 1)
                        img = img.convert("RGB")
                        return (img if has_orient else _flip(img, flip)), True
                elif th.format == rawpy.ThumbFormat.BITMAP and max(th.data.shape[:2]) >= MIN_PREVIEW_PX:
                    return _flip(Image.fromarray(th.data).convert("RGB"), flip), True
            except Exception:
                pass  # no usable preview -> develop
        big = max(r.sizes.width, r.sizes.height) >= 5200
        rgb = r.postprocess(use_camera_wb=True, no_auto_bright=False, output_bps=8, half_size=big)
        return Image.fromarray(rgb), False   # postprocess() already applies the rotation
