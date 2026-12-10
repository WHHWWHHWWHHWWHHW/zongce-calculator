"""AI_PROVIDER 与外发前脱敏。"""

import io
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PIL import Image

from zongce_ai import AiDisabledError, AiProvider, AiUnavailableError, image_extractor
from zongce_ai.privacy import Pseudonymizer, log_digest
from zongce_ai.providers import image_recognition_available


def test_none_provider_refuses_images() -> None:
    with pytest.raises(AiDisabledError, match="AI_PROVIDER=none"):
        image_extractor(AiProvider.NONE).extract(b"\x89PNG", "image/png")


def test_remote_not_connected() -> None:
    with pytest.raises(AiUnavailableError, match="尚未接入"):
        image_extractor(AiProvider.REMOTE).extract(b"%PDF", "application/pdf")
    assert not image_recognition_available(AiProvider.NONE)


def test_unavailable_local_ocr(monkeypatch: pytest.MonkeyPatch) -> None:
    modules = Mock(side_effect=ImportError)
    monkeypatch.setattr("zongce_ai.providers.import_module", modules)
    assert not image_recognition_available(AiProvider.LOCAL)
    modules.side_effect = None
    engine = modules.return_value.OcrEngine
    engine.available_recognizer_languages = [
        SimpleNamespace(language_tag="en-US"),
        SimpleNamespace(language_tag="zh-Hans-CN"),
    ]
    engine.try_create_from_language.return_value = None
    with pytest.raises(AiUnavailableError, match="语言包"):
        image_extractor(AiProvider.LOCAL).extract(b"", "image/png")


def test_local_ocr_spacing_limits_and_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    class Engine(Mock):
        max_image_dimension = 128

    engine = Engine()
    binding = Mock()
    binding.OcrEngine.available_recognizer_languages = [SimpleNamespace(language_tag="zh-Hans")]
    binding.OcrEngine.try_create_from_language.return_value = engine
    binding.SoftwareBitmap.create_copy_from_buffer.return_value = nullcontext(object())
    monkeypatch.setattr("zongce_ai.providers.import_module", lambda _name: binding)
    assert image_recognition_available(AiProvider.LOCAL)
    extractor = image_extractor(AiProvider.LOCAL)
    with pytest.raises(AiUnavailableError, match="无法读取"):
        extractor.extract(b"invalid", "image/png")

    def png(width: int) -> bytes:
        buf = io.BytesIO()
        Image.new("L", (width, 16)).save(buf, format="PNG")
        return buf.getvalue()

    with pytest.raises(AiUnavailableError, match="尺寸"):
        extractor.extract(png(129), "image/png")
    operation = engine.recognize_async.return_value
    operation.wait.return_value = SimpleNamespace(name="STARTED")
    with pytest.raises(AiUnavailableError, match="超时"):
        extractor.extract(png(64), "image/png")
    operation.cancel.assert_called_once()
    operation.wait.return_value = SimpleNamespace(name="COMPLETED")
    words = [
        SimpleNamespace(text=t, bounding_rect=SimpleNamespace(x=x, width=10, height=10))
        for t, x in [("张", 0), ("三", 10), ("李四", 30)]
    ]
    operation.get_results.return_value.lines = [SimpleNamespace(words=words)]
    assert extractor.extract(png(64), "image/png") == "张三 李四"


def test_pseudonymizer() -> None:
    p = Pseudonymizer(b"k" * 16)
    token = p.student("TEST01001")
    assert token != "TEST01001"
    assert token == p.student("TEST01001")  # 稳定
    assert token != Pseudonymizer(b"j" * 16).student("TEST01001")  # 依赖密钥
    assert p.restore(token) == "TEST01001"
    assert (p.name("测试学生甲"), p.name("测试学生乙"), p.name("测试学生甲")) == (
        "学生1", "学生2", "学生1",
    )  # fmt: skip
    assert "TEST01001" not in log_digest("TEST01001 一等奖")
    with pytest.raises(ValueError, match="16 字节"):
        Pseudonymizer(b"short")
