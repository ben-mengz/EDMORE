"""TwinApiError: an AutoScript call the twin refuses (sent to the client as an ApiException with this code)."""


class TwinApiError(Exception):
    GENERAL_ERROR = 0x0001

    def __init__(self, message, code=GENERAL_ERROR):
        super().__init__(message)
        self.code = code
