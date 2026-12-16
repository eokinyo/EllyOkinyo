"""Record live official responses once, and replay them offline.

The pipeline's tests run on recorded sample responses, with no network. A
recording is a directory with manifest.json (one entry per request: method,
URL, request body, status, content type, and the validators ETag and
Last-Modified) and bodies/ (the response bytes, gzip compressed).

Recording and replay both patch requests.Session.request, so every call the
pipeline makes (GET, POST, HEAD, streamed downloads) goes through them.

The UN WPP bulk files are large (about 45 MB together). For those two files the
recording keeps only the rows the pipeline reads: the 11 countries and the
Medium variant. Rows are copied byte for byte, nothing is changed, and the
manifest marks the entry as filtered with the rule used.

No request header is recorded, so no Authorization header or token can end up
in a fixture.
"""
import gzip
import hashlib
import io
import json
from pathlib import Path

import requests

from .countries import ISO3

WPP_MARK = "population.un.org/wpp/assets/"


class RecordingError(RuntimeError):
    pass


def sources_cache_file(url):
    from . import sources
    for u, name in ((sources.WPP_DEMOG, "WPP2024_Demographic_Indicators_Medium.csv.gz"),
                    (sources.WPP_AGE, "WPP2024_PopulationByAge5GroupSex_Medium.csv.gz")):
        if url == u:
            p = sources.CACHE_DIR / name
            return p if p.exists() else None
    return None


def _key(method, url, body):
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8", "replace")
    elif body is not None and not isinstance(body, str):
        body = json.dumps(body, sort_keys=True)
    return f"{method.upper()} {url}" + (f" {body}" if body else "")


def _body_of(kwargs):
    if kwargs.get("json") is not None:
        return json.dumps(kwargs["json"])
    return kwargs.get("data")


def filter_wpp(raw_gz):
    """Keep the header and the rows for the 11 countries with Variant Medium. Returns new gzip bytes."""
    text = gzip.decompress(raw_gz)
    lines = text.split(b"\n")
    header = lines[0]
    cols = header.decode("utf-8-sig").rstrip("\r").split(",")
    i_iso, i_var = cols.index("ISO3_code"), cols.index("Variant")
    keep = [header]
    wanted = set(ISO3)
    for line in lines[1:]:
        if not line.strip():
            continue
        cells = line.decode("utf-8").rstrip("\r").split(",")
        if cells[i_iso] in wanted and cells[i_var] == "Medium":
            keep.append(line)
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as fh:
        fh.write(b"\n".join(keep) + b"\n")
    return buf.getvalue()


class Recorder:
    def __init__(self, out_dir):
        self.dir = Path(out_dir)
        self.entries = []
        self._orig = None

    def __enter__(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "bodies").mkdir(exist_ok=True)
        self._orig = requests.Session.request
        rec = self

        def request(session, method, url, **kwargs):
            resp = rec._orig(session, method, url, **kwargs)
            rec._save(method, url, _body_of(kwargs), resp)
            return resp

        requests.Session.request = request
        return self

    def __exit__(self, *exc):
        requests.Session.request = self._orig
        (self.dir / "manifest.json").write_text(json.dumps(
            {"note": "Recorded live official responses. Request headers are not recorded.",
             "entries": self.entries}, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        return False

    def _save(self, method, url, body, resp):
        content = resp.content
        if resp.status_code == 304:
            # a conditional request answered "unchanged": record the full copy that is on disk instead
            local = sources_cache_file(url)
            if local is None:
                raise RecordingError(f"304 for {url} but no cached copy to record")
            content = local.read_bytes()
            resp_status = 200
            meta = local.with_name(local.name + ".meta.json")
            if meta.exists():
                m = json.loads(meta.read_text())
                resp_headers = {"ETag": m.get("etag"), "Last-Modified": m.get("last_modified"),
                                "Content-Type": resp.headers.get("Content-Type")}
            else:
                resp_headers = dict(resp.headers)
        else:
            resp_status = resp.status_code
        if resp.status_code != 304:
            resp_headers = dict(resp.headers)
        entry = {"method": method.upper(), "url": url, "status": resp_status,
                 "content_type": resp_headers.get("Content-Type"),
                 "etag": resp_headers.get("ETag"), "last_modified": resp_headers.get("Last-Modified")}
        if body is not None:
            entry["request_body"] = body if isinstance(body, str) else json.dumps(body)
        if WPP_MARK in url and resp_status == 200 and method.upper() == "GET":
            content = filter_wpp(content)
            entry["filtered"] = "rows kept: ISO3_code in the 11 countries and Variant Medium; rows copied unchanged"
        name = hashlib.sha256(_key(method, url, body).encode()).hexdigest()[:20] + ".gz"
        with gzip.open(self.dir / "bodies" / name, "wb") as fh:
            fh.write(content)
        entry["body"] = "bodies/" + name
        self.entries = [e for e in self.entries if not (
            e["method"] == entry["method"] and e["url"] == entry["url"]
            and e.get("request_body") == entry.get("request_body"))]
        self.entries.append(entry)


class Replay:
    """Serve recorded responses. An unrecorded request raises, so a test can never reach the network."""

    def __init__(self, rec_dir, overrides=None):
        self.dir = Path(rec_dir)
        man = json.loads((self.dir / "manifest.json").read_text(encoding="utf-8"))
        self.map = {}
        for e in man["entries"]:
            self.map[_key(e["method"], e["url"], e.get("request_body"))] = e
        self.overrides = overrides or {}  # key prefix -> (status, body bytes) or exception instance
        self.calls = []
        self._orig = None

    def __enter__(self):
        self._orig = requests.Session.request
        rp = self

        def request(session, method, url, **kwargs):
            return rp._serve(method, url, _body_of(kwargs), kwargs.get("headers") or {})

        requests.Session.request = request
        return self

    def __exit__(self, *exc):
        requests.Session.request = self._orig
        return False

    def _serve(self, method, url, body, headers):
        key = _key(method, url, body)
        self.calls.append(key)
        for prefix, action in self.overrides.items():
            if key.startswith(prefix):
                if isinstance(action, Exception):
                    raise action
                status, content = action
                return self._response(method, url, status, content, {})
        entry = self.map.get(key)
        if entry is None and body is not None:
            entry = self.map.get(_key(method, url, None))
        if entry is None:
            raise RecordingError(f"no recorded response for: {key}")
        with gzip.open(self.dir / entry["body"], "rb") as fh:
            content = fh.read()
        status = entry["status"]
        hdrs = {}
        if entry.get("etag"):
            hdrs["ETag"] = entry["etag"]
        if entry.get("last_modified"):
            hdrs["Last-Modified"] = entry["last_modified"]
        if entry.get("content_type"):
            hdrs["Content-Type"] = entry["content_type"]
        # conditional GET: the recorded validator still matches, so the file is unchanged
        if method.upper() == "GET" and status == 200 and (
                (headers.get("If-None-Match") and headers.get("If-None-Match") == entry.get("etag"))
                or (headers.get("If-Modified-Since") and headers.get("If-Modified-Since") == entry.get("last_modified"))):
            status, content = 304, b""
        return self._response(method, url, status, content, hdrs)

    @staticmethod
    def _response(method, url, status, content, hdrs):
        r = requests.Response()
        r.status_code = status
        r._content = content
        r.headers.update(hdrs)
        r.url = url
        r.request = requests.Request(method, url).prepare()
        r.encoding = "utf-8"
        r.raw = io.BytesIO(content)  # streamed downloads read from raw
        return r
