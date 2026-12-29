"""Fill a new Pinecone index with every product in the catalog.

Run it on a machine with a GPU (see notebooks/index_products.ipynb):
    python -m backend.index_catalog [--limit N] [--batch-size 64]

It is safe to run again: products already in the index are skipped.
"""

import argparse
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path

import requests
from dotenv import load_dotenv
from PIL import Image

from .database import SessionLocal
from .models import Product
from .seed_from_mapping import seed

OLD_INDEX_NAME = "fashion-gallery"  # kept as a backup, never write to it
DIMENSION = 512
DOWNLOAD_WORKERS = 16
TRIES = 3


def spread(items: list, count: int) -> list:
    """Pick `count` items spaced evenly over the whole list."""
    if count >= len(items):
        return items
    return [items[i * len(items) // count] for i in range(count)]


def with_retries(action, what: str):
    """Run action(). Wait and try again if it fails."""
    for attempt in range(1, TRIES + 1):
        try:
            return action()
        except Exception as e:
            print(f"{what} failed (try {attempt} of {TRIES}): {e}")
            if attempt == TRIES:
                raise
            time.sleep(2 * attempt)


def download_image(product):
    """Return (product, image, None), or (product, None, error) if it fails."""
    error = None
    for attempt in range(TRIES):
        try:
            response = requests.get(product.image_url, timeout=30)
            response.raise_for_status()
            # convert() reads the whole file, so a broken image fails here.
            image = Image.open(BytesIO(response.content)).convert("RGB")
            return product, image, None
        except Exception as e:
            error = e
            if attempt < TRIES - 1:
                time.sleep(2**attempt)
    return product, None, error


def build_metadata(product) -> dict:
    metadata = {
        "name": product.name or "",
        "category": product.category or "",
        "style_code": product.style_code or "",
        "price_min": float(product.price_min or 0),
        "price_max": float(product.price_max or 0),
        "image_url": product.image_url,
        "in_stock": int(product.in_stock if product.in_stock is not None else 1),
        "likes": int(product.likes or 0),
        # Saved as text. main.py turns it back into a list.
        "color_swatches": json.dumps(product.color_swatches or []),
    }
    # Pinecone does not accept empty (null) values.
    if product.social_label is not None:
        metadata["social_label"] = product.social_label
    return metadata


def load_products() -> list:
    seed()  # does nothing if the catalog is already there
    with SessionLocal() as session:
        return session.query(Product).order_by(Product.id).all()


def open_index():
    """Return the new Pinecone index, or stop with a clear message."""
    load_dotenv(Path(__file__).with_name(".env"))
    name = os.getenv("PINECONE_INDEX_NAME", "").strip()
    if not name or name == OLD_INDEX_NAME:
        raise SystemExit(
            "Set PINECONE_INDEX_NAME to a new index, for example fashion-gallery-v2. "
            f"'{OLD_INDEX_NAME}' is the backup and must not be changed."
        )

    # Imported here because it needs the Pinecone settings.
    from .vector_store import get_index

    index = get_index()  # creates the index if it is missing
    if index is None:
        raise SystemExit("Could not open the Pinecone index. Check your API key.")
    dimension = index.describe_index_stats().dimension
    if dimension != DIMENSION:
        raise SystemExit(f"Index '{name}' has dimension {dimension}, not {DIMENSION}.")
    return index


def get_existing_ids(index) -> set:
    def read_all():
        # list() gives one page of ids at a time.
        return {vector_id for page in index.list() for vector_id in page}

    return with_retries(read_all, "Listing the index")


def load_model():
    # Imported here because torch is slow to load.
    import torch

    from .embeddings import get_model_and_processor

    model, _ = get_model_and_processor()
    device = "cuda" if torch.cuda.is_available() else "cpu"
    model.to(device)
    print(f"Model is running on: {device}")


def upload(index, products: list, batch_size: int):
    """Embed and upload products batch by batch.

    Returns (added count, failed ids, a few vectors to check later).
    """
    load_model()
    from .embeddings import get_image_embeddings

    sample_ids = {str(p.id) for p in spread(products, 5)}
    samples = {}
    added = 0
    failed = []

    with ThreadPoolExecutor(max_workers=DOWNLOAD_WORKERS) as pool:
        # Only one batch of images is in memory at a time.
        for start in range(0, len(products), batch_size):
            batch = products[start : start + batch_size]
            good = []
            for product, image, error in pool.map(download_image, batch):
                if image is None:
                    print(f"Skipping product {product.id}: {error}")
                    failed.append(str(product.id))
                else:
                    good.append((product, image))

            if good:
                embeddings = get_image_embeddings([image for _, image in good])
                vectors = [
                    {
                        "id": str(product.id),
                        "values": values,
                        "metadata": build_metadata(product),
                    }
                    for (product, _), values in zip(good, embeddings)
                ]
                # Not vector_store.upsert_vectors: it hides errors.
                try:
                    with_retries(lambda: index.upsert(vectors=vectors), "Upload")
                except Exception:
                    raise SystemExit(
                        f"Stopped: upload keeps failing. {added} added in this run. "
                        "Run the same command again to continue."
                    )
                added += len(vectors)
                for vector in vectors:
                    if vector["id"] in sample_ids:
                        samples[vector["id"]] = vector["values"]

            print(f"Progress: {start + len(batch)} of {len(products)}")

    return added, failed, samples


def check_search(index, samples: dict):
    """Search with a product's own embedding. It should find itself."""
    print("Checking search:")
    for product_id, values in samples.items():
        for attempt in range(5):
            matches = with_retries(
                lambda: index.query(vector=values, top_k=1), "Search"
            ).matches
            # A score of 1 with another id means it has the same picture.
            found = bool(matches) and (
                matches[0].id == product_id or matches[0].score >= 0.9999
            )
            if found:
                break
            time.sleep(2)  # new vectors can take a moment to show up

        if not matches:
            print(f"  {product_id}: NOT OK, no match yet")
        else:
            result = "OK" if found else "NOT OK"
            top = matches[0]
            print(f"  {product_id}: {result}, top match {top.id} ({top.score:.4f})")


def main():
    parser = argparse.ArgumentParser(description="Index the catalog in Pinecone.")
    parser.add_argument("--limit", type=int, help="trial run with N products")
    parser.add_argument("--batch-size", type=int, default=64)
    args = parser.parse_args()
    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be 1 or more")
    # Bigger batches can pass Pinecone's request size limit (2 MB).
    if not 1 <= args.batch_size <= 100:
        parser.error("--batch-size must be from 1 to 100")

    index = open_index()
    products = load_products()
    if args.limit:
        products = spread(products, args.limit)

    existing = get_existing_ids(index)
    todo = [p for p in products if str(p.id) not in existing]
    already = len(products) - len(todo)
    print(f"Products: {len(products)}, already in index: {already}, to add: {len(todo)}")

    added, failed, samples = 0, [], {}
    if todo:
        added, failed, samples = upload(index, todo, args.batch_size)

    print(f"\nAdded: {added}\nAlready there: {already}\nFailed: {len(failed)}")
    if failed:
        print("Failed ids: " + ", ".join(failed))
    if samples:
        check_search(index, samples)
    if failed:
        raise SystemExit("Some products failed. Run the same command again.")


if __name__ == "__main__":
    main()
