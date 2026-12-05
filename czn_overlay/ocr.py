"""OCR: lecture du texte affiche a l'ecran (RapidOCR par defaut, Tesseract en secours).

On lit toute l'image : les noms de cartes sont parfois styles (difficiles a OCR) mais le
texte d'effet des cartes, lui, est net. L'appariement exploite les deux.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class TextBlock:
    """Un bloc de texte reconnu, avec sa boite en coordonnees de l'image fournie."""

    text: str
    x: int
    y: int
    w: int
    h: int
    score: float

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    @staticmethod
    def from_quad(quad, text: str, score: float) -> "TextBlock":
        xs = [float(p[0]) for p in quad]
        ys = [float(p[1]) for p in quad]
        return TextBlock(
            text=str(text).strip(),
            x=int(round(min(xs))),
            y=int(round(min(ys))),
            w=int(round(max(xs) - min(xs))),
            h=int(round(max(ys) - min(ys))),
            score=float(score),
        )


class RapidOcrEngine:
    name = "rapidocr"

    def __init__(self) -> None:
        from rapidocr_onnxruntime import RapidOCR

        self._engine = RapidOCR()

    def read(self, image: np.ndarray, min_score: float = 0.35) -> list[TextBlock]:
        # use_cls=False : la passe « orientation des lignes » est inutile ici (le jeu
        # n'affiche que du texte horizontal) et c'est une portion notable du cout OCR.
        try:
            result, _ = self._engine(image, use_cls=False)
        except TypeError:  # ancienne signature du moteur
            result, _ = self._engine(image)
        blocks: list[TextBlock] = []
        for quad, text, score in result or []:
            block = TextBlock.from_quad(quad, text, float(score))
            if block.text and block.score >= min_score:
                blocks.append(block)
        return blocks


class TesseractEngine:
    name = "tesseract"

    def __init__(self, cmd: str | None = None, lang: str = "eng") -> None:
        import pytesseract

        if cmd:
            pytesseract.pytesseract.tesseract_cmd = cmd
        self._pytesseract = pytesseract
        self._lang = lang

    def read(self, image: np.ndarray, min_score: float = 0.35) -> list[TextBlock]:
        gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
        data = self._pytesseract.image_to_data(gray, lang=self._lang, output_type=self._pytesseract.Output.DICT)
        blocks: list[TextBlock] = []
        for i, text in enumerate(data["text"]):
            text = (text or "").strip()
            conf = float(data["conf"][i])
            if not text or conf < min_score * 100:
                continue
            blocks.append(
                TextBlock(text=text, x=int(data["left"][i]), y=int(data["top"][i]),
                          w=int(data["width"][i]), h=int(data["height"][i]), score=conf / 100.0)
            )
        return blocks


def create_engine(cfg) -> object:
    """Choisit le moteur OCR: 'auto' essaie RapidOCR puis Tesseract."""
    requested = str(cfg.get("ocr.engine", "auto") or "auto").lower()
    errors: list[str] = []

    if requested in ("auto", "rapidocr"):
        try:
            return RapidOcrEngine()
        except Exception as exc:  # paquet absent ou modele indisponible
            errors.append(f"rapidocr: {exc}")
    if requested in ("auto", "tesseract"):
        try:
            return TesseractEngine(cfg.get("ocr.tesseract_cmd"), lang=str(cfg.get("ocr.lang", "eng")))
        except Exception as exc:
            errors.append(f"tesseract: {exc}")
    raise RuntimeError("no OCR engine available -> " + "; ".join(errors))


def upscale(image: np.ndarray, factor: float = 3.0) -> np.ndarray:
    if factor <= 1:
        return image
    return cv2.resize(image, None, fx=factor, fy=factor, interpolation=cv2.INTER_CUBIC)


def enhance_for_names(image: np.ndarray, upscale_factor: float = 3.0) -> np.ndarray:
    """Pre-traitement pour les noms styles (texte clair sur illustration chargee)."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) if image.ndim == 3 else image
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8)).apply(gray)
    tophat = cv2.morphologyEx(clahe, cv2.MORPH_TOPHAT, np.ones((9, 9), np.uint8))
    sharpened = cv2.filter2D(clahe, -1, np.array([[0, -1, 0], [-1, 5, -1], [0, -1, 0]]))
    best = np.maximum(tophat * 2, sharpened)
    _, binary = cv2.threshold(best, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    mixed = cv2.addWeighted(cv2.resize(upscale(gray), None, fx=upscale_factor, fy=upscale_factor), 0.65,
                            cv2.resize(cv2.bitwise_or(binary, cv2.bitwise_not(binary)), None,
                                       fx=upscale_factor, fy=upscale_factor), 0.35, 0)
    return mixed
