"""AI 提供方（CLAUDE.md §8 M4）：AI_PROVIDER=none|local|remote，默认 none。

- local：Windows 系统简体中文 OCR，在内存中识别活动名单。
- none 默认关闭识别；remote 尚未接入。
"""

import io
from enum import StrEnum
from importlib import import_module
from typing import Any, Protocol

from PIL import Image, ImageOps


class AiProvider(StrEnum):
    NONE = "none"
    LOCAL = "local"
    REMOTE = "remote"


class AiDisabledError(RuntimeError):
    """AI_PROVIDER=none 时请求了需要 AI 的功能。"""


class AiUnavailableError(RuntimeError):
    """配置了 local / remote，但对应的识别服务尚未接入。"""


class ImageExtractor(Protocol):
    def extract(self, data: bytes, content_type: str) -> str: ...


class _Disabled:
    def extract(self, data: bytes, content_type: str) -> str:
        raise AiDisabledError("未启用 AI 识别（AI_PROVIDER=none），请上传 Excel 或 CSV 表格")


class _NotConnected:
    def __init__(self, provider: AiProvider) -> None:
        self.provider = provider

    def extract(self, data: bytes, content_type: str) -> str:
        raise AiUnavailableError(f"AI_PROVIDER={self.provider.value} 的识别服务尚未接入")


def _chinese_engine() -> Any:
    try:
        ocr = import_module("winrt.windows.media.ocr").OcrEngine
        for language in ocr.available_recognizer_languages:
            if language.language_tag.startswith("zh-Hans"):
                engine = ocr.try_create_from_language(language)
                if engine is not None:
                    return engine
    except (ImportError, OSError, RuntimeError) as exc:
        raise AiUnavailableError("本机 OCR 需要 Windows 和已安装的系统识别组件") from exc
    raise AiUnavailableError("请先安装 Windows 简体中文 OCR 语言包")


def _recognize(engine: Any, bitmap: Any) -> str:
    operation = engine.recognize_async(bitmap)
    if operation.wait(20).name == "STARTED":
        operation.cancel()
        raise AiUnavailableError("本机 OCR 识别超时，请拆分图片后重试")
    result = operation.get_results()
    lines = []
    for line in result.lines:
        words = []
        right = None
        for word in line.words:
            rect = word.bounding_rect
            # Windows 在中文字符间插入空格。按位置保留姓名和列之间真实的间距。
            if right is not None and rect.x - right > 0.35 * rect.height:
                words.append(" ")
            words.append(word.text)
            right = rect.x + rect.width
        lines.append("".join(words))
    return "\n".join(lines)


class _Windows:
    def extract(self, data: bytes, content_type: str) -> str:
        engine = _chinese_engine()
        try:
            imaging = import_module("winrt.windows.graphics.imaging")
            with Image.open(io.BytesIO(data), formats=("PNG", "JPEG")) as img:
                if (
                    max(img.size) > type(engine).max_image_dimension
                    or img.width * img.height > 20_000_000
                ):
                    raise AiUnavailableError("图片尺寸超过本机 OCR 限制，请缩小后重试")
                gray = ImageOps.exif_transpose(img).convert("L")
            with imaging.SoftwareBitmap.create_copy_from_buffer(
                gray.tobytes(), imaging.BitmapPixelFormat.GRAY8, gray.width, gray.height
            ) as bitmap:
                return _recognize(engine, bitmap)
        except AiUnavailableError:
            raise
        except (
            OSError,
            ValueError,
            ImportError,
            RuntimeError,
            Image.DecompressionBombError,
        ) as exc:
            raise AiUnavailableError("本机 OCR 无法读取图片或识别超时，请检查文件后重试") from exc


def image_recognition_available(provider: AiProvider) -> bool:
    if provider is not AiProvider.LOCAL:
        return False
    try:
        _chinese_engine()
    except AiUnavailableError:
        return False
    return True


def image_extractor(provider: AiProvider) -> ImageExtractor:
    if provider is AiProvider.NONE:
        return _Disabled()
    if provider is AiProvider.LOCAL:
        return _Windows()
    return _NotConnected(provider)
