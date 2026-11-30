"""A recording stand-in for real HTTP services, built on httpx.MockTransport."""
import httpx


class Recorder:
    """Answers each request with the next scripted response (the last one repeats) and keeps every request."""

    def __init__(self, *responses: httpx.Response) -> None:
        self.requests: list[httpx.Request] = []
        self._responses = list(responses)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        scripted = self._responses.pop(0) if len(self._responses) > 1 else self._responses[0]
        return httpx.Response(scripted.status_code, headers=scripted.headers, content=scripted.content)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self))
