"""An explicit, public error for a model that declined an image input."""
from fastapi import HTTPException


class ImageInputRejected(HTTPException):
    """Fixed output for Creator, LTI chat and API clients. Never include a provider response."""

    code = "imageRejected"
    message = "The model could not read this image. Check the image or select a model that supports images."

    def __init__(self):
        super().__init__(422, {"code": self.code, "message": self.message})
