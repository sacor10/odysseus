from services.stt.stt_service import STTService
from services.tts.tts_service import TTSService


def test_tts_disabled_toggle_blocks_synthesis(monkeypatch, tmp_path):
    service = TTSService(cache_dir=str(tmp_path))
    calls = {"endpoint": 0, "kokoro": 0}

    monkeypatch.setattr(service, "_load_settings", lambda: {
        "tts_enabled": False,
        "tts_provider": "endpoint:voice-endpoint",
        "tts_model": "tts-1",
        "tts_voice": "alloy",
        "tts_speed": "1",
    })

    def fake_endpoint(*args, **kwargs):
        calls["endpoint"] += 1
        return b"audio"

    def fake_kokoro():
        calls["kokoro"] += 1
        return None

    monkeypatch.setattr(service, "_synthesize_api", fake_endpoint)
    monkeypatch.setattr(service, "_get_kokoro", fake_kokoro)

    assert service.available is False
    assert service.synthesize("hello") is None
    assert calls == {"endpoint": 0, "kokoro": 0}


def test_stt_disabled_toggle_blocks_transcription(monkeypatch):
    service = STTService()
    calls = {"endpoint": 0, "whisper": 0}

    monkeypatch.setattr(service, "_load_settings", lambda: {
        "stt_enabled": False,
        "stt_provider": "endpoint:transcribe-endpoint",
        "stt_model": "whisper-1",
        "stt_language": "",
    })

    def fake_endpoint(*args, **kwargs):
        calls["endpoint"] += 1
        return "transcript"

    def fake_whisper():
        calls["whisper"] += 1
        return None

    monkeypatch.setattr(service, "_transcribe_api", fake_endpoint)
    monkeypatch.setattr(service, "_get_whisper", fake_whisper)

    assert service.available is False
    assert service.transcribe(b"audio") is None
    assert calls == {"endpoint": 0, "whisper": 0}


def test_desktop_local_speech_models_require_explicit_choice(monkeypatch, tmp_path):
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.delenv("ODYSSEUS_STT_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_TTS_MODEL", raising=False)
    stt = STTService()
    tts = TTSService(cache_dir=str(tmp_path))
    stt._whisper_model = object()
    tts._kokoro = object()
    monkeypatch.setattr(stt, "_load_settings", lambda: {"stt_model": "base"})

    assert stt._get_whisper() is None
    assert tts._get_kokoro() is None
    monkeypatch.setenv("ODYSSEUS_STT_MODEL", "tiny")
    monkeypatch.setenv("ODYSSEUS_TTS_MODEL", "Qwen/model")
    assert stt._get_whisper() is None
    assert tts._get_kokoro() is None
    monkeypatch.setenv("ODYSSEUS_STT_MODEL", "base")
    monkeypatch.setenv("ODYSSEUS_TTS_MODEL", "hexgrad/Kokoro-82M")
    assert stt._get_whisper() is stt._whisper_model
    assert tts._get_kokoro() is tts._kokoro


def test_desktop_remote_speech_requires_explicit_supported_model(monkeypatch, tmp_path):
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.delenv("ODYSSEUS_STT_MODEL", raising=False)
    monkeypatch.delenv("ODYSSEUS_TTS_MODEL", raising=False)
    stt = STTService()
    tts = TTSService(cache_dir=str(tmp_path))
    stt_settings = {"stt_enabled": True, "stt_provider": "endpoint:one", "stt_model": "chosen", "stt_language": ""}
    tts_settings = {
        "tts_enabled": True, "tts_provider": "endpoint:one", "tts_model": "chosen",
        "tts_voice": "alloy", "tts_speed": "1",
    }
    monkeypatch.setattr(stt, "_load_settings", lambda: stt_settings)
    monkeypatch.setattr(tts, "_load_settings", lambda: tts_settings)
    monkeypatch.setattr(stt, "_transcribe_api", lambda *args: "transcript")
    monkeypatch.setattr(tts, "_synthesize_api", lambda *args: b"audio")

    assert not stt.available and stt.transcribe(b"audio") is None
    assert not tts.available and tts.synthesize("text", use_cache=False) is None
    stt_settings["stt_model"] = tts_settings["tts_model"] = "Qwen/model"
    monkeypatch.setenv("ODYSSEUS_STT_MODEL", "Qwen/model")
    monkeypatch.setenv("ODYSSEUS_TTS_MODEL", "Qwen/model")
    assert not stt.available and stt.transcribe(b"audio") is None
    assert not tts.available and tts.synthesize("text", use_cache=False) is None
    stt_settings["stt_model"] = tts_settings["tts_model"] = "chosen"
    monkeypatch.setenv("ODYSSEUS_STT_MODEL", "chosen")
    monkeypatch.setenv("ODYSSEUS_TTS_MODEL", "chosen")
    assert stt.available and stt.transcribe(b"audio") == "transcript"
    assert tts.available and tts.synthesize("text", use_cache=False) == b"audio"
