"""Tests for src/fetch_inputs.py: ArcGIS paging, retries and the manifest."""

import hashlib
import json
from urllib.parse import parse_qs, urlparse

import pytest
import requests

import fetch_inputs as fi

LAYER = "https://example.test/arcgis/rest/services/X/FeatureServer/0"


class FakeResponse:
    def __init__(self, payload=None, status=200, body=None):
        self.status_code = status
        self.content = body if body is not None else json.dumps(payload).encode()

    def raise_for_status(self):
        if self.status_code >= 400:
            err = requests.HTTPError(f"{self.status_code} error")
            err.response = self
            raise err

    def iter_content(self, _size):
        yield self.content


class FakeArcGIS:
    """Serves layer info, returnCountOnly and paged GeoJSON from a list of ids."""

    def __init__(self, ids, max_record_count=2, count=None, exceeded_on_short=False, fail=0):
        self.ids = ids
        self.max_record_count = max_record_count
        self.count = len(ids) if count is None else count
        self.exceeded_on_short = exceeded_on_short
        self.fail = fail  # number of initial 503s
        self.calls = []

    def get(self, url, params=None, timeout=None, stream=False):  # noqa: ARG002
        self.calls.append((url, dict(params or {})))
        if self.fail:
            self.fail -= 1
            return FakeResponse({}, status=503)
        params = params or {}
        if url == LAYER:
            return FakeResponse(
                {
                    "maxRecordCount": self.max_record_count,
                    "objectIdField": "OBJECTID",
                    "editingInfo": {"dataLastEditDate": 1796393923861},
                }
            )
        assert url == f"{LAYER}/query"
        if params.get("returnCountOnly") == "true":
            return FakeResponse({"count": self.count})
        offset, n = int(params["resultOffset"]), int(params["resultRecordCount"])
        assert params["orderByFields"] == "OBJECTID"
        assert params["outSR"] == 26919
        page = self.ids[offset : offset + n]
        feats = [
            {
                "type": "Feature",
                "id": i,
                "geometry": {"type": "Point", "coordinates": [500000.0 + i, 4900000.0]},
                "properties": {"OBJECTID": i},
            }
            for i in page
        ]
        payload = {
            "type": "FeatureCollection",
            "crs": {"type": "name", "properties": {"name": "EPSG:26919"}},
            "features": feats,
        }
        if len(page) == n or (page and self.exceeded_on_short):
            payload["properties"] = {"exceededTransferLimit": True}
        return FakeResponse(payload)

    def page_calls(self):
        return [p for u, p in self.calls if "resultOffset" in p]


def no_sleep(_s):
    pass


class TestPaging:
    def test_three_full_pages_then_empty(self):
        api = FakeArcGIS([1, 2, 3, 4, 5, 6], max_record_count=2)
        snap = fi.download_layer(api, LAYER, sleep=no_sleep)
        assert [f["properties"]["OBJECTID"] for f in snap.features] == [1, 2, 3, 4, 5, 6]
        assert snap.count == 6
        assert snap.crs == "EPSG:26919"
        offsets = [int(p["resultOffset"]) for p in api.page_calls()]
        # 3 full pages; the 4th (empty) request confirms the end
        assert offsets == [0, 2, 4, 6]
        assert all(int(p["resultRecordCount"]) == 2 for p in api.page_calls())
        assert len(snap.pages) == 3

    def test_short_last_page_stops(self):
        api = FakeArcGIS([10, 20, 30, 40, 50], max_record_count=2)
        snap = fi.download_layer(api, LAYER, sleep=no_sleep)
        assert len(snap.features) == 5
        assert [int(p["resultOffset"]) for p in api.page_calls()] == [0, 2, 4]

    def test_short_page_with_exceeded_limit_keeps_going(self):
        # A server may cap a page below resultRecordCount and say so.
        api = FakeArcGIS([1, 2, 3], max_record_count=2, exceeded_on_short=True)
        snap = fi.download_layer(api, LAYER, sleep=no_sleep)
        assert len(snap.features) == 3
        assert [int(p["resultOffset"]) for p in api.page_calls()] == [0, 2, 4]

    def test_page_size_capped_at_max_record_count(self):
        api = FakeArcGIS([1, 2, 3], max_record_count=2)
        fi.download_layer(api, LAYER, page_size=5000, sleep=no_sleep)
        assert {int(p["resultRecordCount"]) for p in api.page_calls()} == {2}

    def test_count_mismatch_raises(self):
        api = FakeArcGIS([1, 2, 3, 4, 5], max_record_count=2, count=6)
        with pytest.raises(fi.CountMismatchError, match="downloaded 5 features, service reports 6"):
            fi.download_layer(api, LAYER, sleep=no_sleep)

    def test_repeated_ids_raise(self):
        api = FakeArcGIS([1, 2, 2, 3], max_record_count=2)
        with pytest.raises(fi.CountMismatchError, match="repeated"):
            fi.download_layer(api, LAYER, sleep=no_sleep)

    def test_retries_transient_errors_with_backoff(self):
        api = FakeArcGIS([1, 2, 3], max_record_count=2, fail=2)
        sleeps = []
        snap = fi.download_layer(api, LAYER, sleep=sleeps.append)
        assert len(snap.features) == 3
        assert sleeps == [2.0, 4.0]

    def test_gives_up_after_attempts(self):
        api = FakeArcGIS([1], fail=99)
        with pytest.raises(RuntimeError, match="GET failed after retries"):
            fi.download_layer(api, LAYER, sleep=no_sleep)

    def test_arcgis_error_payload_raises(self):
        class ErrorAPI:
            def get(self, *a, **k):  # noqa: ARG002
                return FakeResponse({"error": {"code": 400, "message": "bad"}})

        with pytest.raises(RuntimeError, match="ArcGIS error"):
            fi.arcgis_count(ErrorAPI(), LAYER, sleep=no_sleep)

    def test_redacts_secret_from_errors(self):
        class Fail:
            def get(self, url, params=None, **k):  # noqa: ARG002
                r = FakeResponse({}, status=400)
                err = requests.HTTPError(f"400 for url: {url}?key={params['key']}")
                err.response = r
                raise err

        with pytest.raises(RuntimeError) as exc:
            fi.request_with_retry(
                Fail(), "https://x.test", params={"key": "SECRET123"}, redact="SECRET123"
            )
        assert "SECRET123" not in str(exc.value)
        assert "***" in str(exc.value)


def _entry(name, path, data, **kw):
    return {
        "name": name,
        "path": path,
        "url": kw.pop("url", "https://example.test/" + name),
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "retrieved": "2026-12-06",
        "licence": "test",
        "refetchable": kw.pop("refetchable", True),
        "kind": kw.pop("kind", "http"),
        "notes": 'a "quoted" note with unicode – dash',
        **kw,
    }


class TestManifest:
    def test_roundtrip(self, tmp_path):
        entries = [_entry("a", "data/raw/a/x.bin", b"abc", record_count=3)]
        path = tmp_path / "manifest.toml"
        fi.write_manifest(entries, path)
        assert fi.load_manifest(path) == entries
        text = path.read_text()
        assert text.startswith("# Pinned inputs")
        assert "S4 fills this in" not in text  # S3's Geofabrik placeholder was removed in S4

    def test_upsert_replaces_by_name(self, tmp_path):
        path = tmp_path / "manifest.toml"
        fi.write_manifest([_entry("a", "a", b"1"), _entry("b", "b", b"2")], path)
        fi.upsert_entry(_entry("a", "a2", b"3"), path)
        names = [(e["name"], e["path"]) for e in fi.load_manifest(path)]
        assert names == [("a", "a2"), ("b", "b")]

    def test_duplicate_names_rejected(self, tmp_path):
        path = tmp_path / "manifest.toml"
        fi.write_manifest([_entry("a", "a", b"1"), _entry("a", "b", b"2")], path)
        with pytest.raises(fi.ManifestError, match="duplicate"):
            fi.load_manifest(path)

    def test_verify_good_hash(self, tmp_path):
        (tmp_path / "f.bin").write_bytes(b"hello")
        entries = [_entry("f", "f.bin", b"hello")]
        assert fi.verify(entries, tmp_path) == 0
        assert fi.verify_entry(entries[0], tmp_path)[0]

    def test_verify_bad_hash_same_size(self, tmp_path):
        (tmp_path / "f.bin").write_bytes(b"hellO")
        ok, msg = fi.verify_entry(_entry("f", "f.bin", b"hello"), tmp_path)
        assert not ok and "sha256" in msg

    def test_verify_bad_size_and_missing(self, tmp_path):
        (tmp_path / "f.bin").write_bytes(b"hello!")
        entries = [_entry("f", "f.bin", b"hello"), _entry("g", "g.bin", b"x")]
        assert fi.verify(entries, tmp_path) == 2

    def test_cli_verify_exit_codes(self, tmp_path):
        (tmp_path / "f.bin").write_bytes(b"hello")
        manifest = tmp_path / "manifest.toml"
        entry = _entry("f", str(tmp_path / "f.bin"), b"hello")
        fi.write_manifest([entry], manifest)
        assert fi.main(["--manifest", str(manifest), "verify"]) == 0
        (tmp_path / "f.bin").write_bytes(b"jello")
        assert fi.main(["--manifest", str(manifest), "verify"]) == 1

    def test_fetch_downloads_missing_and_verifies(self, tmp_path):
        data = b"payload"

        class Server:
            def get(self, url, params=None, timeout=None, stream=False):  # noqa: ARG002
                assert url == "https://example.test/f"
                return FakeResponse(body=data)

        entries = [_entry("f", "data/raw/f/1/f.bin", data)]
        assert fi.fetch(entries, root=tmp_path, session=Server()) == 0
        assert (tmp_path / "data/raw/f/1/f.bin").read_bytes() == data

    def test_fetch_wrong_bytes_fails(self, tmp_path):
        class Server:
            def get(self, *a, **k):  # noqa: ARG002
                return FakeResponse(body=b"tampered")

        entries = [_entry("f", "f.bin", b"payload")]
        assert fi.fetch(entries, root=tmp_path, session=Server()) == 1

    def test_fetch_missing_snapshot_is_not_refetched(self, tmp_path):
        class NoNetwork:
            def get(self, *a, **k):
                raise AssertionError("should not download")

        entries = [_entry("s", "s.parquet", b"x", refetchable=False, kind="snapshot")]
        assert fi.fetch(entries, root=tmp_path, session=NoNetwork()) == 1

    def test_fetch_missing_manual_entry_prints_instructions(self, tmp_path, capsys):
        class NoNetwork:
            def get(self, *a, **k):
                raise AssertionError("should not download")

        e = _entry("m", "data/raw/m/1/m.zip", b"x", refetchable=False, kind="manual")
        e["page"] = "https://example.test/downloads"
        assert fi.fetch([e], root=tmp_path, session=NoNetwork()) == 1
        out = capsys.readouterr().out
        assert "by hand" in out and "https://example.test/downloads" in out
        assert "data/raw/m/1/m.zip" in out and e["sha256"] in out

    def test_repo_manifest_parses(self):
        if not fi.MANIFEST_PATH.exists():
            pytest.skip("no data/manifest.toml")
        entries = fi.load_manifest()
        names = {e["name"] for e in entries}
        assert {"cejst1_maine", "cejst2_usa", "eji2024_maine_csv", "conserved_lands"} <= names
        for e in entries:
            assert len(e["sha256"]) == 64
            assert e["size"] > 0
            assert isinstance(e["refetchable"], bool)
            assert not urlparse(e.get("url", "")).query or "key" not in parse_qs(
                urlparse(e["url"]).query
            )
        by_name = {e["name"]: e for e in entries}
        assert by_name["conserved_lands"]["refetchable"] is False


def test_sync_metadata_keeps_other_keys(tmp_path):
    meta = tmp_path / "meta.json"
    meta.write_text(json.dumps({"Maine Conserved Lands (FeatureServer)": {"record_count": 3}}))
    fi.sync_metadata([_entry("cejst2_usa", "c.zip", b"abc")], meta)
    out = json.loads(meta.read_text())
    assert out["Maine Conserved Lands (FeatureServer)"] == {"record_count": 3}
    assert out["manifest"]["cejst2_usa"]["sha256"] == hashlib.sha256(b"abc").hexdigest()
