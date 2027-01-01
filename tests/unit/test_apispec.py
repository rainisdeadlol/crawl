"""OpenAPI/Swagger GET-endpoint enumeration (the katana idea, /crawl shape)."""

import json

from crawl._internal.apispec import spec_endpoints

SPEC = {
    "openapi": "3.0.1",
    "servers": [{"url": "https://api.example.test/v2"}],
    "paths": {
        "/status": {"get": {"responses": {"200": {"description": "ok"}}}},
        "/users/{id}": {
            "get": {
                "parameters": [
                    {"name": "id", "in": "path", "schema": {"type": "integer"},
                     "example": 7}
                ],
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/orders/{ref}": {
            "get": {
                "parameters": [
                    {"name": "ref", "in": "path", "schema": {"type": "string"}}
                ],
                "responses": {"200": {"description": "ok"}},
            }
        },
        "/reports": {"post": {"responses": {"201": {"description": "made"}}}},
    },
}


def _dumps(spec):
    return json.dumps(spec)


def test_get_endpoints_filled_and_queued():
    got = spec_endpoints(_dumps(SPEC), "https://api.example.test/openapi.json")
    assert got == ["https://api.example.test/v2/status", "https://api.example.test/v2/users/7"]


def test_post_only_route_never_queued():
    got = spec_endpoints(_dumps(SPEC), "https://api.example.test/openapi.json")
    assert all("reports" not in u for u in got)


def test_unfillable_template_dropped_not_guessed():
    got = spec_endpoints(_dumps(SPEC), "https://api.example.test/openapi.json")
    assert all("orders" not in u for u in got)


def test_enum_and_default_fill():
    spec = {
        "openapi": "3.0.1",
        "paths": {
            "/a/{x}": {"get": {"parameters": [
                {"name": "x", "in": "path", "schema": {"type": "string", "enum": ["aa", "bb"]}}]}},
            "/b/{y}": {"get": {"parameters": [
                {"name": "y", "in": "path", "schema": {"type": "string", "default": "dd"}}]}},
        },
    }
    got = spec_endpoints(_dumps(spec), "https://h.test/spec.json")
    assert got == ["https://h.test/a/aa", "https://h.test/b/dd"]


def test_v2_swagger_base_path():
    spec = {
        "swagger": "2.0",
        "basePath": "/api/v1",
        "host": "legacy.example.test",
        "paths": {"/ping": {"get": {}}},
    }
    got = spec_endpoints(_dumps(spec), "https://legacy.example.test/spec.json")
    assert got == ["https://legacy.example.test/api/v1/ping"]


def test_relative_server_resolves_to_fetch_origin():
    spec = {"openapi": "3.0.1", "servers": [{"url": "/rel"}], "paths": {"/ping": {"get": {}}}}
    got = spec_endpoints(_dumps(spec), "https://h.test/x/spec.json")
    assert got == ["https://h.test/rel/ping"]


def test_limit_caps_output():
    spec = {"openapi": "3.0.1", "paths": {f"/r{i}": {"get": {}} for i in range(30)}}
    got = spec_endpoints(_dumps(spec), "https://h.test/spec.json", limit=5)
    assert len(got) == 5


def test_non_spec_and_garbage_return_empty():
    assert spec_endpoints(json.dumps({"a": 1}), "https://h.test/x.json") == []
    assert spec_endpoints("not json", "https://h.test/x.json") == []
    assert spec_endpoints("", "https://h.test/x.json") == []


def test_https_only():
    spec = {"openapi": "3.0.1", "paths": {"/p": {"get": {}}}}
    got = spec_endpoints(_dumps(spec), "file:///tmp/spec.json")
    assert got == []
