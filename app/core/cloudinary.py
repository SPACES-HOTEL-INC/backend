"""Cloudinary image hosting.

Credentials come from settings and are applied once at import time, so any
module that imports this is ready to upload.
"""

import asyncio
import cloudinary
import cloudinary.uploader
from ..config import settings

# secure=True forces HTTPS delivery URLs.
cloudinary.config(
    cloud_name=settings.CLOUDINARY_CLOUD_NAME,
    api_key=settings.CLOUDINARY_API_KEY,
    api_secret=settings.CLOUDINARY_API_SECRET,
    secure=True,
)

async def upload_image_to_cloudinary(file_obj, folder: str = "spaces") -> str:
    """Upload an image file to Cloudinary and return its secure HTTPS URL."""
    missing = [
        name
        for name, value in (
            ("CLOUDINARY_CLOUD_NAME", settings.CLOUDINARY_CLOUD_NAME),
            ("CLOUDINARY_API_KEY", settings.CLOUDINARY_API_KEY),
            ("CLOUDINARY_API_SECRET", settings.CLOUDINARY_API_SECRET),
        )
        if not value
    ]
    if missing:
        raise RuntimeError(
            "Cloudinary is not configured: missing " + ", ".join(missing)
        )

    result = await asyncio.to_thread(
        cloudinary.uploader.upload,
        file_obj,
        folder=folder,
        resource_type="image",
        overwrite=False,
    )
    secure_url = result.get("secure_url")
    if not secure_url:
        raise RuntimeError("Cloudinary upload returned no secure URL")
    return secure_url