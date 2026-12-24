"""routes/waterfall.py: the spectrum relay passes the supervisor's bytes through."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))
from flask import Flask  # noqa: E402
from routes import waterfall as wf  # noqa: E402


def _client():
    app = Flask(__name__)
    app.register_blueprint(wf.waterfall_bp)
    return app.test_client()


def test_spectrum_relay_passes_bytes_and_content_type(monkeypatch):
    body = b'{"running": true, "seq": 3, "bands": {}}'
    monkeypatch.setattr(wf, '_control_get_raw', lambda path, timeout=10.0: (200, body))
    r = _client().get('/api/waterfall?since=2&span=300')
    assert r.status_code == 200 and r.data == body
    assert r.mimetype == 'application/json'


def test_spectrum_relay_keeps_status_and_503_on_failure(monkeypatch):
    monkeypatch.setattr(wf, '_control_get_raw', lambda path, timeout=10.0: (503, b'{"running": false}'))
    r = _client().get('/api/spectrum')
    assert r.status_code == 503 and r.get_json() == {'running': False}

    def boom(path, timeout=10.0):
        raise FileNotFoundError('no socket')
    monkeypatch.setattr(wf, '_control_get_raw', boom)
    r = _client().get('/api/spectrum')
    assert r.status_code == 503 and r.get_json()['running'] is False
