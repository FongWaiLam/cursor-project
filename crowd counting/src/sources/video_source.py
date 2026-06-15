from collections.abc import Iterator
from pathlib import Path

import cv2
import numpy as np


def is_live_source(source: int | str) -> bool:
    if isinstance(source, int):
        return True
    if isinstance(source, str):
        lowered = source.lower()
        if lowered.isdigit():
            return True
        if lowered.startswith(("rtsp://", "http://", "https://")):
            return True
    return False


class VideoSource:
    def __init__(self, source: int | str):
        self.source = source
        self.is_live = is_live_source(source)
        self.cap = cv2.VideoCapture(source)
        if not self.cap.isOpened():
            raise RuntimeError(f"Unable to open video source: {source}")

        if self.is_live:
            self.cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)

        fps = self.cap.get(cv2.CAP_PROP_FPS)
        self.fps = fps if fps and fps > 0 else 30.0
        self.width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        self.height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

    def read(self) -> np.ndarray | None:
        ok, frame = self.cap.read()
        if not ok:
            return None
        return frame

    def frames(self) -> Iterator[np.ndarray]:
        while True:
            frame = self.read()
            if frame is None:
                break
            yield frame

    def release(self) -> None:
        self.cap.release()

    def is_file(self) -> bool:
        if self.is_live:
            return False
        return Path(str(self.source)).is_file()
