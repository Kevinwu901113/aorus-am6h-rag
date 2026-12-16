"""HTTPS transfers for the public, SHA-256 pinned model and engine installers."""
from http.client import HTTPException, IncompleteRead
import re
from ssl import SSLError
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _HTTPSRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise ValueError("Refusing non-HTTPS redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def urlopen(request, *, timeout):
    return build_opener(_HTTPSRedirect()).open(request, timeout=timeout)


def _extent(response, offset, previous):
    """Return start, exclusive end and total. Unknown full length requires the final digest."""
    if not response.geturl().startswith("https://"):
        raise ValueError("Refusing non-HTTPS response")
    headers = response.headers
    if headers.get("Content-Encoding", "identity").lower() != "identity":
        raise ValueError("Unexpected encoded download")
    length = headers.get("Content-Length")
    if length is not None:
        if not re.fullmatch(r"[0-9]+", length) or not int(length):
            raise ValueError("Invalid Content-Length")
        length = int(length)
    if response.status == 200 and "Content-Range" not in headers:
        start, end, total = 0, length, length
    elif response.status == 206 and offset:
        m = re.fullmatch(r"bytes ([0-9]+)-([0-9]+)/([0-9]+)", headers.get("Content-Range", ""))
        if not m:
            raise ValueError("Invalid Content-Range")
        start, last, total = map(int, m.groups())
        end = last + 1
        if start != offset or not start < end <= total or length not in (None, end - start):
            raise ValueError("Content-Range does not match offset, length or total")
    else:
        raise ValueError(f"Unexpected download response HTTP {response.status}")
    if previous is not None and total not in (None, previous):
        raise ValueError("Download size changed during retry")
    return start, end or previous, total or previous


def download_file(url, out, *, opener, timeout):
    """Populate one empty staging file. Callers must verify its pinned SHA-256 before use."""
    if not url.startswith(("https://github.com/ggml-org/llama.cpp/releases/download/",
                           "https://huggingface.co/")):
        raise ValueError("Expected a pinned public HTTPS download")
    if out.seek(0, 2):
        raise ValueError("Expected an empty temporary file")
    total = None
    failures = 0
    # A proxy may consistently cut a large transfer into a few MiB per request.
    # Bound both total requests and consecutive retries without new high-water progress.
    best = 0
    for attempt in range(1, 513):
        offset = out.tell()
        request = Request(url, headers={"Accept-Encoding": "identity"})
        if offset:
            request.add_header("Range", f"bytes={offset}-")
        try:
            with opener(request, timeout=timeout) as response:
                start, end, total = _extent(response, offset, total)
                if not start:  # HTTP 200 means the server ignored Range.
                    out.seek(0)
                    out.truncate()
                while True:
                    try:
                        block = response.read(1024 * 1024)
                    except IncompleteRead as exc:
                        if exc.partial and (end is None or out.tell() + len(exc.partial) < end):
                            out.write(exc.partial)
                        raise
                    if not block:
                        break
                    if end is not None and out.tell() + len(block) > end:
                        raise ValueError("Response body exceeds declared length")
                    out.write(block)
                if total is None or out.tell() == total:
                    return
                reason = f"short response, expected {total} bytes"
        except HTTPError as exc:
            exc.close()
            if exc.code not in (408, 429, 500, 502, 503, 504):
                raise RuntimeError(f"Download failed with HTTP {exc.code}") from None
            reason = f"HTTP {exc.code}"
        except (ConnectionError, TimeoutError, SSLError, HTTPException, URLError) as exc:
            reason = type(exc).__name__
        position = out.tell()
        failures = 0 if position > best else failures + 1
        best = max(best, position)
        if failures >= 4 or attempt == 512:
            raise RuntimeError(f"Download failed after {attempt} requests at {position} bytes ({reason})")
        print(f"Retrying download at {position} bytes ({reason})", file=sys.stderr, flush=True)
        time.sleep(0.25 * 2**failures)
