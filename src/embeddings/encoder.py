"""
Embedding Generation Service

Generates vector embeddings for web documents using sentence-transformers.
Supports batch processing and multiple embedding models.
"""

import logging
from typing import Optional, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from tqdm import tqdm

logger = logging.getLogger(__name__)


# Available embedding models
EMBEDDING_MODELS = {
    # Fast and efficient
    "all-MiniLM-L6-v2": {
        "dim": 384,
        "max_length": 256,
        "description": "Fast, good quality for most tasks",
        "speed": "fast"
    },
    # Balanced
    "all-mpnet-base-v2": {
        "dim": 768,
        "max_length": 384,
        "description": "High quality, balanced speed",
        "speed": "medium"
    },
    # High quality
    "e5-large-v2": {
        "dim": 1024,
        "max_length": 512,
        "description": "Best quality, slower",
        "speed": "slow"
    },
    # Multilingual
    "paraphrase-multilingual-MiniLM-L12-v2": {
        "dim": 384,
        "max_length": 384,
        "description": "Multilingual support (50+ languages)",
        "speed": "medium"
    }
}


@dataclass
class EmbeddingResult:
    """Result of embedding generation."""
    text: str
    embedding: list[float]
    model: str
    dim: int
    truncated: bool = False


class EmbeddingEncoder:
    """
    Generate embeddings using sentence-transformers.

    Usage:
        encoder = EmbeddingEncoder(model_name="all-MiniLM-L6-v2")

        # Single text
        result = encoder.encode("Hello world")
        print(result.embedding)

        # Batch processing
        for batch in encoder.encode_batch(texts):
            print(batch[0].embedding)
    """

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
        device: Optional[str] = None,
        batch_size: int = 32,
        max_length: Optional[int] = None,
        normalize: bool = True
    ):
        """
        Initialize the embedding encoder.

        Args:
            model_name: Name of the sentence-transformer model
            device: Device to use ('cuda', 'cpu', or None for auto)
            batch_size: Batch size for encoding
            max_length: Maximum sequence length (uses model default if None)
            normalize: Whether to normalize embeddings
        """
        self.model_name = model_name
        self.batch_size = batch_size
        self.normalize = normalize

        if model_name not in EMBEDDING_MODELS:
            logger.warning(f"Unknown model {model_name}, using default settings")
            self.dim = 384
            self.max_length = max_length or 256
        else:
            model_config = EMBEDDING_MODELS[model_name]
            self.dim = model_config["dim"]
            self.max_length = max_length or model_config["max_length"]

        # Lazy load model
        self._model = None
        self._device = device

    @property
    def model(self):
        """Lazy load the model."""
        if self._model is None:
            try:
                from sentence_transformers import SentenceTransformer
            except ImportError:
                raise ImportError(
                    "sentence-transformers not installed. "
                    "Run: pip install sentence-transformers"
                )

            logger.info(f"Loading model {self.model_name}...")
            self._model = SentenceTransformer(self.model_name)

            if self._device:
                self._model = self._model.to(self._device)

            logger.info(f"Model loaded on device: {self._model.device}")

        return self._model

    def encode(
        self,
        text: str,
        show_progress: bool = False
    ) -> EmbeddingResult:
        """
        Generate embedding for a single text.

        Args:
            text: Input text
            show_progress: Show progress bar

        Returns:
            EmbeddingResult object
        """
        # Truncate if needed
        truncated = len(text) > self.max_length * 4  # Rough char estimate
        if truncated:
            text = text[:self.max_length * 4]

        # Generate embedding
        embedding = self.model.encode(
            text,
            normalize_embeddings=self.normalize,
            show_progress_bar=show_progress
        )

        return EmbeddingResult(
            text=text,
            embedding=embedding.tolist(),
            model=self.model_name,
            dim=self.dim,
            truncated=truncated
        )

    def encode_batch(
        self,
        texts: list[str],
        show_progress: bool = True
    ) -> list[EmbeddingResult]:
        """
        Generate embeddings for multiple texts.

        Args:
            texts: List of input texts
            show_progress: Show progress bar

        Returns:
            List of EmbeddingResult objects
        """
        # Truncate texts if needed
        truncated_flags = []
        processed_texts = []

        for text in texts:
            truncated = len(text) > self.max_length * 4
            truncated_flags.append(truncated)
            processed_texts.append(text[:self.max_length * 4] if truncated else text)

        # Generate embeddings in batch
        embeddings = self.model.encode(
            processed_texts,
            batch_size=self.batch_size,
            normalize_embeddings=self.normalize,
            show_progress_bar=show_progress
        )

        # Create results
        results = []
        for i, (text, embedding) in enumerate(zip(texts, embeddings)):
            results.append(EmbeddingResult(
                text=text,
                embedding=embedding.tolist(),
                model=self.model_name,
                dim=self.dim,
                truncated=truncated_flags[i]
            ))

        return results

    def encode_stream(
        self,
        texts: Iterator[str],
        show_progress: bool = True
    ) -> Iterator[list[EmbeddingResult]]:
        """
        Generate embeddings for a stream of texts, yielding batches.

        Args:
            texts: Iterator of texts
            show_progress: Show progress bar

        Yields:
            Lists of EmbeddingResult objects (batches)
        """
        batch = []

        for text in texts:
            batch.append(text)

            if len(batch) >= self.batch_size:
                yield self.encode_batch(batch, show_progress=False)
                batch = []

        # Yield remaining
        if batch:
            yield self.encode_batch(batch, show_progress=False)


class DocumentEmbedder:
    """
    Generate embeddings for web documents.

    Combines title and content for better semantic representation.

    Usage:
        embedder = DocumentEmbedder()

        embedding = embedder.embed_document({
            "title": "Machine Learning Guide",
            "content": "This is a guide..."
        })
    """

    # Templates for combining title and content
    TEMPLATES = {
        "default": "{title}\n\n{content}",
        "query": "Document about: {title}\n\n{content}",
        "e5": "passage: {title}\n\n{content}"  # E5 models work best with prefix
    }

    def __init__(
        self,
        model_name: str = "all-MiniLM-L6-v2",
        template: str = "default",
        max_content_length: int = 8000,
        **kwargs
    ):
        """
        Initialize document embedder.

        Args:
            model_name: Embedding model name
            template: Template for combining title/content
            max_content_length: Maximum content length to use
            **kwargs: Additional arguments for EmbeddingEncoder
        """
        self.encoder = EmbeddingEncoder(model_name, **kwargs)
        self.template = template
        self.max_content_length = max_content_length

    def _prepare_text(self, document: dict) -> str:
        """Prepare document text for embedding."""
        title = document.get('title', '')
        content = document.get('content', '')

        # Truncate content
        if len(content) > self.max_content_length:
            # Try to truncate at sentence boundary
            truncate_pos = self.max_content_length
            for i in range(min(200, len(content) - self.max_content_length)):
                if content[self.max_content_length + i] in '.!?':
                    truncate_pos = self.max_content_length + i + 1
                    break
            content = content[:truncate_pos]

        template = self.TEMPLATES.get(self.template, self.TEMPLATES["default"])
        return template.format(title=title, content=content)

    def embed_document(
        self,
        document: dict,
        show_progress: bool = False
    ) -> list[float]:
        """
        Generate embedding for a document.

        Args:
            document: Document dict with 'title' and 'content'
            show_progress: Show progress bar

        Returns:
            Embedding vector
        """
        text = self._prepare_text(document)
        result = self.encoder.encode(text, show_progress)
        return result.embedding

    def embed_documents(
        self,
        documents: list[dict],
        show_progress: bool = True
    ) -> list[list[float]]:
        """
        Generate embeddings for multiple documents.

        Args:
            documents: List of document dicts
            show_progress: Show progress bar

        Returns:
            List of embedding vectors
        """
        texts = [self._prepare_text(doc) for doc in documents]
        results = self.encoder.encode_batch(texts, show_progress)
        return [r.embedding for r in results]


def main():
    """CLI entry point for embedding generation."""
    import argparse
    import json
    import sys

    parser = argparse.ArgumentParser(description="Generate embeddings")
    parser.add_argument(
        "--model",
        default="all-MiniLM-L6-v2",
        choices=list(EMBEDDING_MODELS.keys()),
        help="Embedding model to use"
    )
    parser.add_argument(
        "--input",
        help="Input JSONL file with documents"
    )
    parser.add_argument(
        "--output",
        help="Output JSONL file with embeddings"
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=32,
        help="Batch size for encoding"
    )
    parser.add_argument(
        "--text",
        help="Single text to encode (for testing)"
    )
    parser.add_argument(
        "--list-models",
        action="store_true",
        help="List available models"
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    if args.list_models:
        print("\nAvailable Embedding Models:")
        print("-" * 60)
        for name, config in EMBEDDING_MODELS.items():
            print(f"  {name}:")
            print(f"    Dimensions: {config['dim']}")
            print(f"    Max Length: {config['max_length']}")
            print(f"    Speed: {config['speed']}")
            print(f"    Description: {config['description']}")
        return

    # Single text test
    if args.text:
        encoder = EmbeddingEncoder(args.model)
        result = encoder.encode(args.text)
        print(f"\nEmbedding for: '{args.text}'")
        print(f"Model: {result.model}")
        print(f"Dimensions: {result.dim}")
        print(f"Embedding (first 10): {result.embedding[:10]}")
        return

    # Batch processing
    if not args.input:
        print("Error: --input required for batch processing")
        sys.exit(1)

    encoder = EmbeddingEncoder(args.model, batch_size=args.batch_size)

    input_file = Path(args.input)
    output_file = Path(args.output) if args.output else input_file.with_suffix('.embedded.jsonl')

    documents = []
    with open(input_file, 'r') as f:
        for line in f:
            if line.strip():
                documents.append(json.loads(line))

    print(f"Processing {len(documents)} documents...")

    texts = [doc.get('content', '') for doc in documents]
    results = encoder.encode_batch(texts)

    with open(output_file, 'w') as f:
        for doc, result in zip(documents, results):
            doc['embedding'] = result.embedding
            doc['embedding_model'] = result.model
            f.write(json.dumps(doc) + '\n')

    print(f"Wrote {len(documents)} documents to {output_file}")


if __name__ == "__main__":
    main()
