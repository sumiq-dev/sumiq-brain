"""Tests for hybrid voice input:
- Per-provider/model native audio capability detection (options.supports_audio)
- Audio upload, inline playback endpoint (/api/uploads/{id}/audio), CSP/Permissions-Policy headers
- Native audio delivery in OpenAIChat (input_audio) and AntigravityChat (_attachments/ symlink)
- Automatic transcription fallback for text-only models (Claude, Codex) and /audio/transcriptions API
"""

from __future__ import annotations

import json
import struct
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from fastapi.testclient import TestClient

import aibrain.extractors as extractors
from aibrain.harness import attachments as attmod
from aibrain.harness.attachments import Attachments
from aibrain.harness.chat import AntigravityChat, OpenAIChat
from aibrain.harness.options import provider_info, supports_audio
from aibrain.harness.recipes import standard_recipe
from aibrain.harness.server import create_app
from aibrain.harness.toolbox import ApprovalBroker, Toolbox
from aibrain.settings import AgentSpec, Provider
from test_harness import make_runtime


def make_wav_bytes(samples: int = 800, rate: int = 16000) -> bytes:
    """Minimal valid 16-bit mono PCM WAV."""
    data = b"\x00\x00" * samples
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + len(data), b"WAVE",
        b"fmt ", 16, 1, 1, rate, rate * 2, 2, 16,
        b"data", len(data),
    )
    return header + data


def test_supports_audio_per_provider_and_model():
    agy = Provider("antigravity", "antigravity")
    assert supports_audio(agy, "gemini-4-neon") is True
    assert supports_audio(agy, "gemini-pro-orchestrator") is True
    assert supports_audio(agy, "claude-opus-5-5") is False

    oai = Provider("local", "openai", {"base_url": "http://127.0.0.1:11434/v1"})
    assert supports_audio(oai, "gemma4:e2b") is True
    assert supports_audio(oai, "gpt-audio") is True
    assert supports_audio(oai, "gpt-4o-audio-preview") is True
    assert supports_audio(oai, "qwen3:1.7b") is False

    forced = Provider("custom", "openai", {"base_url": "http://127.0.0.1:11434/v1", "audio_input": True})
    assert supports_audio(forced, "my-model") is True
    disabled = Provider("no-audio", "antigravity", {"audio_input": False})
    assert supports_audio(disabled, "gemini-4-neon") is False

    assert supports_audio(Provider("claude", "claude_code"), "opus") is False
    assert supports_audio(Provider("anth", "anthropic"), "claude-opus-5-5") is False
    assert supports_audio(Provider("codex", "codex"), "gpt-6.3-astra") is False

    info = provider_info(oai, configured_model="gemma4:e2b")
    assert info["audio"] is True


def test_audio_attachment_native_and_transcribed_prompt(tmp_path, monkeypatch):
    wav = make_wav_bytes()
    monkeypatch.setattr(attmod, "extract_text", lambda p: "Check the gacha rates note.\n")
    store = Attachments(tmp_path)
    meta = store.add("voice-20261225.wav", wav)
    assert meta["kind"] == "audio" and meta["mime"] == "audio/wav" and meta["chars"] > 0

    # Native audio model receives direct-listen prompt (no redundant transcript bloat)
    native_prompt = store.prompt([meta], can_file=True, native_audio=True)
    assert "listen to it directly" in native_prompt
    assert "Check the gacha rates note." not in native_prompt

    # Text-only model receives the extracted transcript inline
    text_prompt = store.prompt([meta], can_file=True, native_audio=False)
    assert "transcribed" in text_prompt and "Check the gacha rates note." in text_prompt

    # Audio payload for engines
    payload = store.audio(meta)
    assert payload["format"] == "wav" and payload["data"]


def test_audio_attachment_without_transcriber_warns_text_only_model(tmp_path, monkeypatch):
    monkeypatch.setattr(attmod, "extract_text", lambda p: None)
    store = Attachments(tmp_path)
    meta = store.add("clip.wav", make_wav_bytes())
    assert meta["kind"] == "audio" and meta["chars"] == 0
    prompt = store.prompt([meta], can_file=False, native_audio=False)
    assert "cannot listen to raw audio" in prompt


def test_upload_audio_endpoint_and_mic_headers(vault, tmp_path, monkeypatch):
    monkeypatch.setattr(attmod, "extract_text", lambda p: None)
    rt = make_runtime(vault, tmp_path, {"kind": "anthropic", "api_key_env": "K"})
    client = TestClient(create_app(rt, token="t"))
    h = {"Authorization": "Bearer t"}

    wav = make_wav_bytes()
    r = client.post("/api/uploads?name=voice.wav", content=wav, headers=h)
    assert r.status_code == 200
    assert "microphone=(self)" in r.headers.get("permissions-policy", "")
    assert "media-src 'self' blob:" in r.headers.get("content-security-policy", "")
    meta = r.json()
    assert meta["kind"] == "audio" and meta["name"] == "voice.wav"

    got = client.get(f"/api/uploads/{meta['id']}/audio", headers=h)
    assert got.status_code == 200 and got.content == wav
    assert client.get(f"/api/uploads/{meta['id']}/image", headers=h).status_code == 404


def test_openai_chat_sends_input_audio_block(vault, tmp_path):
    captured = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            captured.append(body)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            chunk = {"id": "c1", "object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"content": "Heard your voice!"}, "finish_reason": "stop"}]}
            self.wfile.write(f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n".encode())

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        spec = AgentSpec(
            role="chat",
            provider=Provider("local", "openai", {"base_url": f"http://127.0.0.1:{srv.server_port}/v1"}),
            model="gpt-audio",
        )
        events = []
        tb = Toolbox(vault, standard_recipe(), "agent:test", events.append, ApprovalBroker(), "r1", threading.Event())
        eng = OpenAIChat(spec, tb, events.append, threading.Event(), tmp_path / "sess")
        state = {}
        res = eng.turn(state, "System", "Listen", images=[], audio=[{"name": "v.wav", "mime": "audio/wav",
                                                                     "format": "wav", "path": "/tmp/v.wav",
                                                                     "data": "QUFB"}])
        assert res.status == "done"
        user_msg = captured[0]["messages"][-1]
        assert isinstance(user_msg["content"], list)
        audio_blocks = [b for b in user_msg["content"] if b.get("type") == "input_audio"]
        assert audio_blocks == [{"type": "input_audio", "input_audio": {"data": "QUFB", "format": "wav"}}]
    finally:
        srv.shutdown()


def test_antigravity_with_media_links_audio(vault, tmp_path):
    wav_file = tmp_path / "voice.wav"
    wav_file.write_bytes(make_wav_bytes())
    spec = AgentSpec(role="chat", provider=Provider("agy", "antigravity"), model="gemini-4-neon")
    tb = Toolbox(vault, standard_recipe(), "agent:test", lambda e: None, ApprovalBroker(), "r1", threading.Event())
    eng = AntigravityChat(spec, tb, lambda e: None, threading.Event(), tmp_path / "sess")
    eng.workdir.mkdir(parents=True)
    out = eng._with_media("What did I say?", images=[], audio=[{"path": str(wav_file)}])
    assert "[Attached audio: call read_file on " in out and "-voice.wav]" in out
    copied = list((eng.workdir / "_attachments").glob("*-voice.wav"))
    assert len(copied) == 1 and copied[0].read_bytes() == wav_file.read_bytes()


def test_transcribe_api_endpoint_fallback(tmp_path, monkeypatch):
    wav = tmp_path / "memo.wav"
    wav.write_bytes(make_wav_bytes())
    monkeypatch.setattr(extractors.shutil, "which", lambda name: None)
    monkeypatch.setenv("BRAIN_TRANSCRIBE_URL", "http://127.0.0.1:9999/v1")

    seen = {}

    class FakeResp:
        def __enter__(self):
            return self
        def __exit__(self, *a):
            return False
        def read(self):
            return json.dumps({"text": "Transcribed via API."}).encode()

    def fake_open(req, timeout=120):
        seen["url"] = req.full_url
        seen["body"] = req.data
        return FakeResp()

    monkeypatch.setattr(extractors.urllib.request, "urlopen", fake_open)
    assert extractors.extract_text(wav) == "Transcribed via API.\n"
    assert seen["url"] == "http://127.0.0.1:9999/v1/audio/transcriptions"
    assert b'filename="memo.wav"' in seen["body"]
    # tiny sanity wait to keep unused import clean
    assert time.monotonic() > 0
