"""Two offline OCR backends. Output coordinates refer to the full capture."""
import asyncio
import re
import time

import cv2


class LocalOCR:
    def __init__(self, name="rapid"):
        self.name = name
        if name == "rapid":
            from rapidocr_onnxruntime import RapidOCR
            self.model = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1,
                                  det_limit_type="max", det_limit_side_len=960)
        elif name == "windows":
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine
            self.model = OcrEngine.try_create_from_language(Language("zh-Hans-CN"))
            if not self.model:
                raise RuntimeError("Windows simplified Chinese OCR unavailable")
        else:
            raise ValueError(name)

    async def _windows(self, image):
        from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat
        from winrt.windows.storage.streams import DataWriter
        h, w = image.shape[:2]
        writer = DataWriter()
        writer.write_bytes(cv2.cvtColor(image, cv2.COLOR_BGR2BGRA).tobytes())
        bitmap = SoftwareBitmap.create_copy_from_buffer(writer.detach_buffer(), BitmapPixelFormat.BGRA8, w, h)
        result = await self.model.recognize_async(bitmap)
        lines = []
        for line in result.lines:
            rects = [word.bounding_rect for word in line.words]
            if rects:
                box = (min(r.x for r in rects), min(r.y for r in rects),
                       max(r.x+r.width for r in rects), max(r.y+r.height for r in rects))
                lines.append((line.text, box, None))
        bitmap.close()
        return lines

    def read(self, frame):
        started = time.perf_counter()
        image = frame.image
        if self.name == "rapid":
            result, _ = self.model(image, use_cls=False)
            lines = []
            for polygon, text, score in result or []:
                x, y = zip(*polygon)
                lines.append((text, (min(x), min(y), max(x), max(y)), float(score)))
        else:
            lines = asyncio.run(self._windows(image))
        items = []
        for text, box, score in lines:
            if self.name == "windows":
                text = re.sub(r"(?<=[一-鿿0-9，。：！？])\s+(?=[一-鿿0-9，。：！？])", "", text)
            bounds = [round(v)+frame.origin[i % 2] for i, v in enumerate(box)]
            items.append(dict(text=text.strip(), box=bounds, confidence=score,
                              time_ms=frame.time_ms, frame=frame.number))
        return items, (time.perf_counter()-started)*1000
