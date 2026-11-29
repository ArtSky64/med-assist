"""Verify the public HTTPS endpoint and its HTTP redirect without credentials."""
import argparse
import ssl
from urllib.error import HTTPError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file, code, message, headers, new_url):
        return None


def check(url):
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise ValueError("Supply an HTTPS URL without credentials")
    origin = urlunsplit(("https", parsed.netloc, "", "", ""))
    opener = build_opener(HTTPSHandler(context=ssl.create_default_context()), NoRedirect())
    with opener.open(Request(origin + "/healthz"), timeout=10) as response:
        if response.status != 200:
            raise ValueError("HTTPS health endpoint is not available")
    http_url = urlunsplit(("http", parsed.netloc, "/healthz", "", ""))
    try:
        opener.open(Request(http_url), timeout=10).close()
    except HTTPError as exc:
        if exc.code not in {301, 302, 307, 308}:
            raise ValueError("HTTP does not redirect to HTTPS") from None
        destination = urlsplit(exc.headers.get("Location", ""))
        if destination.scheme != "https" or destination.netloc != parsed.netloc:
            raise ValueError("HTTP redirect points to another origin")
    else:
        raise ValueError("HTTP endpoint did not redirect")
    print("Trusted HTTPS certificate, health endpoint and HTTP redirect verified.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    args = parser.parse_args()
    try:
        check(args.url)
    except Exception:
        parser.exit(1, "HTTPS check failed. Check certificate, DNS and redirect configuration.\n")


if __name__ == "__main__":
    main()
