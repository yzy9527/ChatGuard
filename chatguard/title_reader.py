from __future__ import annotations

import hashlib
import threading
import time

import mss
import numpy as np
from PIL import Image

from .key_guard import dpi
from .win_monitor import WindowInfo


def find_divider(channel, scale):
    """A continuous vertical stroke separates the session list and chat."""
    row = channel.astype(np.int16)
    middle = row[:, 1:-1]
    low = np.minimum(row[:, :-2], row[:, 2:])
    high = np.maximum(row[:, :-2], row[:, 2:])
    peaks = ((middle < low - 5) | (middle > high + 5)).mean(axis=0)
    columns = np.flatnonzero(peaks > .88) + 1
    candidates = columns[(columns >= round(155 * scale)) &
                         (columns < channel.shape[1] - round(90 * scale))]
    return int(candidates[0]) if len(candidates) else None


def toolbar_anchor(channel, scale):
    """Return the first free slot after the left cluster of toolbar icons."""
    rows = channel[:, :round(125 * scale)].mean(axis=1)
    lines = np.flatnonzero((rows[1:-1] + 5 < rows[:-2]) &
                           (rows[1:-1] + 5 < rows[2:])) + 1
    for line in reversed(lines):
        if np.ptp(channel[line, :round(125 * scale)]) > 8:
            continue
        center = int(line) + round(22 * scale)
        radius = round(10 * scale)
        band = channel[center-radius:center+radius]
        if len(band) < radius * 2:
            continue
        ink = np.abs(band.astype(np.int16) - np.median(band)) > 70
        cols = np.flatnonzero(ink.sum(axis=0) >= 2)
        if len(cols) < 20 or cols[0] > 45 * scale:
            continue
        cluster = np.split(cols, np.where(np.diff(cols) > 45 * scale)[0] + 1)[0]
        if cluster[-1] > 125 * scale and cluster[-1] + 36 * scale < band.shape[1]:
            return int(cluster[-1]) + round(26 * scale), center
    return None


class TitleReader:
    def __init__(self, config):
        self._ocr_engine = None
        self._local = threading.local()
        self.update_config(config)

    def update_config(self, config):
        self.region = config["title_region"]
        self.confidence = max(.82, float(config["ocr"]["min_confidence"]))
        self.upscale = max(1., float(config["ocr"]["upscale_factor"]))
        self.reset_cache()

    def reset_cache(self):
        self.digest = None
        self.divider = None
        self.toolbar = None
        self._next_layout = 0

    def close(self):
        if hasattr(self._local, "screen"):
            self._local.screen.close()
            del self._local.screen

    def _grab(self, x, y, width, height):
        # Windows capture handles belong to the calling thread.
        if not hasattr(self._local, "screen"):
            self._local.screen = mss.mss()
        try:
            shot = self._local.screen.grab((x, y, x + width, y + height))
            return np.frombuffer(shot.raw, np.uint8).reshape(height, width, 4)
        except Exception:
            self.close()
            raise

    def _header(self, win: WindowInfo):
        scale = dpi(win.hwnd) / 96
        ratio = scale * 96 / self.region.get("dpi", 96)
        top = round(self.region["y_offset"] * ratio)
        height = round(self.region["height"] * ratio)
        width = min(win.width - round(115 * scale), round(1400 * scale))
        if width < 100 or not 0 <= top < top + height <= win.height:
            raise ValueError("Invalid title region")
        header = self._grab(win.left, win.top + top, width, height)
        divider = find_divider(header[:, :, 1], scale)
        # Without a trusted separator do not read list entries as a recipient.
        if divider is None:
            fingerprint = hashlib.blake2b(header, digest_size=12).hexdigest()
            return None, None, "unknown:" + fingerprint
        left = divider + round(4 * scale)
        right = min(width, left + round(self.region["width"] * ratio))
        pixels = np.ascontiguousarray(header[:, left:right])
        digest = hashlib.blake2b(pixels, digest_size=12).hexdigest()
        return divider, pixels, f"{divider}:{digest}"

    def matches(self, win, digest):
        try:
            return self._header(win)[2] == digest
        except Exception:
            return False

    def capture_if_changed(self, win):
        divider, pixels, digest = self._header(win)
        if digest == self.digest:
            return False, None
        self.digest = digest
        self.toolbar = None
        self.divider = divider
        self._next_layout = 0
        return True, None if pixels is None else pixels[:, :, 2::-1].copy()

    def locate_toolbar(self, win):
        if time.monotonic() < self._next_layout:
            return self.toolbar
        self._next_layout = time.monotonic() + 1
        scale = dpi(win.hwnd) / 96
        divider = self.divider or round(self.region["x_offset"] * scale * 96 /
                                        self.region.get("dpi", 96))
        x = divider + round(24 * scale)
        y = round(90 * scale)
        width = min(win.width - x - 8, round(510 * scale))
        if self.toolbar:
            # Verify only the cached edge. Recompute icons after a resize or title change.
            top = self.toolbar[1] - round(22 * scale)
            edge = self._grab(win.left + x, top - 1, round(125 * scale), 3)[:, :, 1]
            rows = edge.mean(axis=1)
            if np.ptp(edge[1]) <= 8 and rows[1] + 5 < min(rows[0], rows[2]):
                return self.toolbar
        self.toolbar = None
        if width > 140 * scale and win.height > y + 60:
            # Only inspect edge and icon contrast. Never OCR or retain the draft.
            strip = self._grab(win.left + x, win.top + y, width, win.height - y)
            anchor = toolbar_anchor(strip[:, :, 1], scale)
            if anchor:
                self.toolbar = (win.left + x + anchor[0], win.top + y + anchor[1])
        return self.toolbar

    def _ensure_engine(self):
        if self._ocr_engine is None:
            from rapidocr_onnxruntime import RapidOCR
            self._ocr_engine = RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)
        return self._ocr_engine

    def _read_line(self, image):
        # The calibrated header is a single upright line. Skip page detection.
        result, _ = self._ensure_engine()(image, use_det=False, use_cls=False)
        if not result:
            return ""
        text, score = result[0]
        return text.strip() if score >= self.confidence else ""

    def recognize_image(self, image):
        if image is None:
            return ""
        background = np.median(image[:, :3], axis=(0, 1))
        contrast = np.max(np.abs(image.astype(np.float32) - background), axis=2)
        # WeCom draws the display name in bold, then a muted department/job.
        # Cut only after a gap followed exclusively by lighter text.
        columns = contrast.max(axis=0)
        dark = np.flatnonzero(columns > 150)
        if dark.size:
            tail = np.flatnonzero(columns > 55)
            tail = tail[tail > dark[-1]]
            if tail.size:
                gaps = np.diff(np.r_[dark[-1], tail])
                breaks = np.flatnonzero(gaps >= max(5, image.shape[0] // 6))
                if breaks.size:
                    end_name = tail[breaks[0]]
                    image = image[:, :end_name]
                    contrast = contrast[:, :end_name]
        ys, xs = np.where(contrast > 55)
        if len(xs) < 10:
            return ""
        x, end = xs.min(), xs.max() + 1
        y, bottom = ys.min(), ys.max() + 1
        if x < 2 or end >= image.shape[1] - 1 or y == 0 or bottom == image.shape[0]:
            return ""
        tight = image[y-1:bottom+1, x-2:end+2]
        first = self._read_line(np.ascontiguousarray(tight))
        padded = image[max(0, y-4):bottom+4, max(0, x-6):end+6]
        size = tuple(round(v * self.upscale) for v in padded.shape[1::-1])
        second = self._read_line(np.asarray(Image.fromarray(padded).resize(size)))
        return self.reconcile(first, second)

    @staticmethod
    def reconcile(first, second):
        if not first or "".join(first.split()) != "".join(second.split()):
            return ""
        if first.endswith(("…", "...")):
            return ""
        return first
