"""Admin image uploads and public, immutable /uploads/ URLs."""

import io
import os
from pathlib import Path
import re
import tempfile
import threading
import uuid

from flask import abort, current_app, jsonify, request, send_from_directory
try:
    from PIL import Image, ImageOps
except ImportError:
    # Fail closed for new uploads without taking the scanner and feeds down.
    Image = ImageOps = None

from config.settings import APP_ASSET_DIR, APP_ASSET_EPHEMERAL


_MAX_BYTES = 5 * 1024 * 1024
MAX_REQUEST_BYTES = _MAX_BYTES + 64 * 1024  # multipart envelope
_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP", ".gif": "GIF"}
_LEGACY = Path(__file__).resolve().parents[1] / "static" / "uploads"
_decoder = threading.Lock()


def _encode(raw: bytes, expected: str) -> tuple[str, bytes]:
    """Restrict the decoder, bound dimensions before loading, and strip metadata."""
    with Image.open(io.BytesIO(raw), formats=[expected]) as image:
        if max(image.size) > 8192 or image.width * image.height > 12_000_000:
            raise ValueError("Image exceeds the pixel limit")
        image.verify()

    # verify() consumes the stream. Reopen to decode the pixels themselves.
    with Image.open(io.BytesIO(raw), formats=[expected]) as image:
        if getattr(image, "is_animated", False):
            raise ValueError("Animated images are unsupported")
        image.load()
        ImageOps.exif_transpose(image, in_place=True)
        fmt = "PNG" if expected == "GIF" else expected
        mode = "RGBA" if image.has_transparency_data and fmt != "JPEG" else "RGB"
        with image.convert(mode) as clean:
            clean.info.clear()
            with io.BytesIO() as output:
                clean.save(output, format=fmt, quality=90)
                return fmt.lower(), output.getvalue()


def _store(name: str, encoded: bytes) -> None:
    directory = Path(APP_ASSET_DIR)
    directory.mkdir(parents=True, exist_ok=True)
    # Write in the target directory so the final rename stays on one volume.
    tmp = tempfile.NamedTemporaryFile(dir=directory, delete=False)
    try:
        with tmp:
            tmp.write(encoded)
        os.replace(tmp.name, directory / name)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def upload_response():
    """Called after the Flask route checks admin access and limits request size."""
    if Image is None:
        current_app.logger.error("Image validation unavailable. Check the Pillow installation.")
        return jsonify(error="Image validation temporarily unavailable."), 503
    file = request.files.get("file")
    if file is None or not file.filename:
        return jsonify(error="Choose an image to upload."), 400
    expected = _FORMATS.get(Path(file.filename).suffix.lower())
    if expected is None:
        return jsonify(error="Choose a PNG, JPEG, WebP or still GIF."), 415
    if not _decoder.acquire(blocking=False):
        return jsonify(error="Another image is processing. Try again shortly."), 429
    try:
        raw = file.stream.read(_MAX_BYTES + 1)
        if len(raw) > _MAX_BYTES:
            return jsonify(error="Choose an image up to 5 MiB."), 413
        try:
            extension, encoded = _encode(raw, expected)
        except (Image.DecompressionBombError, OSError, ValueError, SyntaxError, EOFError):
            return jsonify(error="Use a valid still image up to 12 MP and 8192 pixels per side."), 400
        if len(encoded) > _MAX_BYTES:
            return jsonify(error="The processed image exceeds 5 MiB. Choose a smaller image."), 413
        name = f"{uuid.uuid4().hex}.{extension}"
        _store(name, encoded)
        if APP_ASSET_EPHEMERAL:
            warning = "No Railway volume configured. Uploaded images may disappear on redeploy."
            current_app.logger.warning(warning)
            return jsonify(url=f"/uploads/{name}", warning=warning)
        return jsonify(url=f"/uploads/{name}")
    except OSError:
        current_app.logger.exception("Image storage unavailable")
        return jsonify(error="Could not store this image. Try again later."), 503
    finally:
        _decoder.release()


def serve_asset(filename: str):
    """Accept only generated raster names, including those from the old uploader."""
    if not re.fullmatch(r"[a-f0-9]{32}\.(png|jpg|jpeg|webp|gif)", filename):
        abort(404)
    for directory in (APP_ASSET_DIR, _LEGACY):
        path = Path(directory) / filename
        if path.is_file() and not path.is_symlink():
            response = send_from_directory(directory, filename, max_age=31536000)
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["Content-Security-Policy"] = "default-src 'none'; sandbox"
            return response
    abort(404)
