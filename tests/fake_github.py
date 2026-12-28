"""A pretend GitHub: a web server on this PC with a list of releases, and the installers to download."""
import hashlib
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from lscdj.updates import REPO


class FakeGitHub:
    def __init__(self):
        self.releases, self.files, self.requests = [], {}, []
        self.status = 200                                # what the list of releases answers
        github = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                github.requests.append((self.path, dict(self.headers)))
                if self.path.startswith(f"/repos/{REPO}/releases"):
                    return self.answer(github.status, json.dumps(github.releases).encode())
                body = github.files.get(self.path)
                return self.answer(404, b"") if body is None else self.answer(200, body)

            def answer(self, code, body):
                self.send_response(code)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                try:
                    self.wfile.write(body)
                except ConnectionError:                  # the download was cancelled
                    pass

            def log_message(self, *args):
                pass
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def release(self, version, notes="", setup=None, **more):
        """Add a release, like GitHub the newest first. `setup` = the contents of its installer."""
        assets = []
        if setup is not None:
            name = f"LSC-DJ-Sync-Setup-{version}.exe"
            self.files["/" + name] = setup
            assets = [{"name": name, "size": len(setup), "browser_download_url": f"{self.url}/{name}",
                       "digest": "sha256:" + hashlib.sha256(setup).hexdigest()}]
        self.releases.insert(0, dict({"tag_name": "V" + version, "draft": False, "prerelease": False, "assets": assets,
                                      "html_url": f"https://github.com/{REPO}/releases/tag/V{version}",
                                      "body": f"# Changelog\n\n## {version} (2027-01-01)\n\n{notes}\n"}, **more))
        return self.releases[0]

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()
