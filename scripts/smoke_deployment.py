"""Check an already deployed marketplace with read-only HTTP requests."""

import argparse
import json
import os
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def check_deployment(origin, bypass_token):
    opener = build_opener(NoRedirects())
    headers = {"User-Agent": "Student-Marketplace-Smoke/1.0"}
    if bypass_token:
        headers["x-vercel-protection-bypass"] = bypass_token

    for path, content_type, marker in (
        ("/api/health", "application/json", None),
        ("/", "text/html", b'id="catalog-heading"'),
        ("/static/marketplace.css", "text/css", None),
    ):
        try:
            with opener.open(Request(origin + path, headers=headers), timeout=20) as response:
                if response.status != 200:
                    raise ValueError(f"{path} returned HTTP {response.status}")
                if response.headers.get_content_type() != content_type:
                    raise ValueError(f"{path} did not return {content_type}")
                if path == "/api/health":
                    payload = json.load(response)
                    if not isinstance(payload, dict) or payload.get("status") != "ok" or payload.get("database") != "ok":
                        raise ValueError(f"{path} did not report a ready database")
                elif marker and marker not in response.read():
                    raise ValueError(f"{path} did not render the marketplace catalog")
        except HTTPError as error:
            with error:
                detail = ""
                if path == "/api/health" and error.code == 503:
                    try:
                        payload = json.loads(error.read(4096))
                        if isinstance(payload, dict) and payload.get("schema") == "migration_required":
                            detail = " (pending database migrations)"
                    except (ValueError, OSError):
                        pass
                raise ValueError(f"{path} returned HTTP {error.code}{detail}") from None
        except (URLError, OSError):
            raise ValueError(f"{path} could not be reached") from None
        except (json.JSONDecodeError, UnicodeError):
            raise ValueError(f"{path} returned invalid JSON") from None
        print(f"PASS {path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Deployment origin, e.g. https://example.vercel.app")
    args = parser.parse_args()
    try:
        url = urlsplit(args.url)
        url.port
        if (not url.hostname or url.username is not None or url.path not in ("", "/")
                or url.query or url.fragment):
            raise ValueError
        local_http = url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1")
        if url.scheme != "https" and not local_http:
            raise ValueError
    except ValueError:
        parser.error("provide a bare HTTPS origin, or a local HTTP origin for testing")

    bypass_token = os.environ.get("VERCEL_AUTOMATION_BYPASS_SECRET") if url.scheme == "https" else None
    try:
        check_deployment(f"{url.scheme}://{url.netloc}", bypass_token)
    except ValueError as error:
        parser.exit(1, f"FAIL {error}\n")


if __name__ == "__main__":
    main()
