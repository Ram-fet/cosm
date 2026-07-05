FROM python:3.11-slim

WORKDIR /app

# Install the CPU-only PyTorch wheel first - the default PyPI wheel bundles
# CUDA libraries and is ~2GB+; the CPU wheel is ~200MB. sentence-transformers'
# own torch dependency is then already satisfied when requirements.txt installs.
COPY requirements.txt .
RUN pip install --no-cache-dir torch --index-url https://download.pytorch.org/whl/cpu \
    && pip install --no-cache-dir -r requirements.txt

COPY pipeline.py api.py embed_images.py tag_products.py schema.sql stores.json ./

EXPOSE 8000

CMD ["uvicorn", "api:app", "--host", "0.0.0.0", "--port", "8000"]
