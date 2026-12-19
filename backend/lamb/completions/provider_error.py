"""Protocol failures that can be reported without disclosing any provider diagnostics."""


class MissingModelKey(ValueError):
    """Fixed guidance for a missing setting. No provider or account data."""
    def __init__(self):
        super().__init__("OpenAI API key missing from organization configuration. "
                         "Ask your organization administrator to set it in API Settings.")


class IncompleteStream(RuntimeError):
    """The provider transport ended without a final event. Its text may be useful."""


def upstream_error(problem):
    """Translate at the connector boundary, after counting the original service incident."""
    from lamb import service_log
    if isinstance(problem, ProviderFailure):
        return problem
    return ProviderFailure(timeout=service_log.classify(error=problem) == "timeout")


class ProviderFailure(RuntimeError):
    def __init__(self, *, timeout=False):
        self.status = 504 if timeout else 502
        self.code = "provider_timeout" if timeout else "provider_error"
        super().__init__("The model timed out." if timeout else "The model could not answer.")

    def error(self):
        return {"message": str(self), "type": "provider_error", "code": self.code, "param": None}
