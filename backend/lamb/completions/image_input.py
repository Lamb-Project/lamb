"""Explicit, public errors for a request that a model declined."""
from fastapi import HTTPException


class ModelRefusal(HTTPException):
    """Fixed output for Creator, LTI chat and API clients. Never include a provider response."""

    code = message = ""

    def __init__(self):
        super().__init__(422, {"code": self.code, "message": self.message})
        self.status = self.status_code

    def error(self):
        return {**self.detail, "type": "invalid_request_error", "param": None}


class ImageInputRejected(ModelRefusal):
    code = "imageRejected"
    message = "The model could not read this image. Check the image or select a model that supports images."


class RequestTooLong(ModelRefusal):
    """The instructions, the documents and the conversation together. The question returns to its writer."""
    code = "requestTooLong"
    message = ("This conversation is too long for the model. Start a new conversation, "
               "or use a shorter question or document.")


REFUSALS = {kind.code: kind for kind in (ImageInputRejected, RequestTooLong)}
