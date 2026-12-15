"""Protocol failures that can be reported without disclosing any provider diagnostics."""


class ProviderFailure(RuntimeError):
    def __init__(self, *, timeout=False):
        self.status = 504 if timeout else 502
        self.code = "provider_timeout" if timeout else "provider_error"
        super().__init__("The model timed out." if timeout else "The model could not answer.")

    def error(self):
        return {"message": str(self), "type": "provider_error", "code": self.code, "param": None}
