import os
import logging
import torch
from PIL import Image
from typing import List, Union

from .scoring import cosine_similarity, normalize_score

logger = logging.getLogger(__name__)

# Clothes CLIP — 1.74 GB. On Render free tier (512 MB) this fails to import,
# so have_embeddings = False and the app falls back to keyword search.
# MobileCLIP-S0 is a lightweight alternative (~216 MB) that fits on 512 MB,
# enabling vector search when fashion-clip cannot.
# Set MOBILECLIP_ENABLED=1 env var to attempt loading MobileCLIP-S0; if the
# imports or model download fail, the app gracefully falls back to keyword search.
_USE_MOBILECLIP = os.getenv("MOBILECLIP_ENABLED", "0").strip() in {"1", "true", "True"}

_MODEL_NAME = "patrickjohncyh/fashion-clip"
if _USE_MOBILECLIP:
    _MODEL_NAME = "apple/MobileCLIP-S0"

_model = None
_processor = None

try:
    from transformers import CLIPModel, CLIPProcessor
    _base_imports_ok = True
except Exception as e:
    _base_imports_ok = False
    _base_error = str(e)

def get_model_and_processor():
    global _model, _processor
    if _model is None or _processor is None:
        if not _base_imports_ok:
            raise ImportError(f"CLIP base imports failed: {_base_error}")
        logger.info(f"Lazy loading CLIP model '{_MODEL_NAME}'... (This may take a moment)")
        try:
            _model = CLIPModel.from_pretrained(_MODEL_NAME)
            _processor = CLIPProcessor.from_pretrained(_MODEL_NAME)
            logger.info(f"{_MODEL_NAME} loaded successfully.")
        except Exception as e:
            logger.warning(f"Failed to load {_MODEL_NAME}: {e}")
            _model = None
            _processor = None
            # Stop here, so callers do not use an empty model.
            raise RuntimeError(f"Could not load {_MODEL_NAME}") from e
    return _model, _processor

from starlette.concurrency import run_in_threadpool

def get_image_embedding(image: Union[Image.Image, str]) -> List[float]:
    """Generates a CLIP embedding for a given image (PIL Image or path)."""
    model, processor = get_model_and_processor()
    
    if isinstance(image, str):
        image = Image.open(image)
        
    inputs = processor(images=image, return_tensors="pt")
    with torch.no_grad():
        outputs = model.get_image_features(**inputs)
        
    if hasattr(outputs, 'pooler_output'):
        image_features = outputs.pooler_output
    else:
        image_features = outputs
        
    # Normalize the features
    image_features = image_features / image_features.norm(p=2, dim=-1, keepdim=True)
    return image_features.squeeze().tolist()

def get_image_embeddings(images: list) -> List[List[float]]:
    """Generates CLIP embeddings for many PIL images at once."""
    if not images:
        return []
    model, processor = get_model_and_processor()

    images = [image.convert("RGB") for image in images]
    inputs = processor(images=images, return_tensors="pt").to(model.device)
    with torch.no_grad():
        outputs = model.get_image_features(**inputs)

    if hasattr(outputs, 'pooler_output'):
        image_features = outputs.pooler_output
    else:
        image_features = outputs

    # Normalize the features
    image_features = image_features / image_features.norm(p=2, dim=-1, keepdim=True)
    return image_features.cpu().tolist()

async def get_image_embedding_async(image: Union[Image.Image, str]) -> List[float]:
    return await run_in_threadpool(get_image_embedding, image)

def get_text_embedding(text: str) -> List[float]:
    """Generates a CLIP embedding for a given text."""
    model, processor = get_model_and_processor()
    
    inputs = processor(text=text, return_tensors="pt", padding=True)
    with torch.no_grad():
        outputs = model.get_text_features(**inputs)
    
    if hasattr(outputs, 'pooler_output'):
        text_features = outputs.pooler_output
    else:
        text_features = outputs
        
    # Normalize the features
    text_features = text_features / text_features.norm(p=2, dim=-1, keepdim=True)
    return text_features.squeeze().tolist()

async def get_text_embedding_async(text: str) -> List[float]:
    return await run_in_threadpool(get_text_embedding, text)

def cosine_similarity(vec1: List[float], vec2: List[float]) -> float:
    """Computes cosine similarity between two vectors."""
    from .scoring import cosine_similarity as _cosine_similarity
    return _cosine_similarity(vec1, vec2)

def normalize_score(raw_score: float) -> int:
    """
    Normalizes a raw CLIP cosine similarity score (typically 0.15 - 0.45 range)
    to a human-friendly percentage (0-100%).
    """
    from .scoring import normalize_score as _normalize_score
    return _normalize_score(raw_score)