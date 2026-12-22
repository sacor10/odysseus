import routes.gallery_routes as gallery_routes
import pytest
from fastapi import HTTPException

from routes.gallery import gallery_routes as gallery_implementation


class _TorchSentinel:
    float32 = object()
    float64 = object()


class _FakeTensor:
    def __init__(self, dtype):
        self.dtype = dtype
        self.to_args = None

    def to(self, *args, **kwargs):
        self.to_args = (args, kwargs)
        return self


def test_model_inputs_to_device_casts_mps_float64_to_float32():
    float_tensor = _FakeTensor(_TorchSentinel.float64)
    int_tensor = _FakeTensor("int64")
    plain_value = object()

    result = gallery_routes._model_inputs_to_device(
        {"points": float_tensor, "labels": int_tensor, "plain": plain_value},
        "mps",
        _TorchSentinel,
    )

    assert result["points"] is float_tensor
    assert float_tensor.to_args == ((), {"device": "mps", "dtype": _TorchSentinel.float32})
    assert int_tensor.to_args == (("mps",), {})
    assert result["plain"] is plain_value


@pytest.mark.parametrize(
    "loader,setting,state",
    [
        ("_load_sam_backend", "ODYSSEUS_SAM_MODEL", "_SAM_STATE"),
        ("_load_grounding_backend", "ODYSSEUS_GROUNDING_MODEL", "_GROUNDING_STATE"),
    ],
)
def test_desktop_image_models_require_explicit_supported_choice(monkeypatch, loader, setting, state):
    monkeypatch.setenv("ODYSSEUS_DESKTOP_LOCAL", "1")
    monkeypatch.delenv(setting, raising=False)
    load = getattr(gallery_implementation, loader)
    with pytest.raises(HTTPException) as exc:
        load()
    assert exc.value.status_code == 409
    monkeypatch.setenv(setting, "Qwen/model")
    with pytest.raises(HTTPException) as exc:
        load()
    assert exc.value.status_code == 409
    chosen = {"model": object()}
    monkeypatch.setattr(gallery_implementation, state, {"chosen-model": chosen})
    monkeypatch.setenv(setting, "chosen-model")
    assert load() is chosen

