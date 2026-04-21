"""Tests for the ingestion pipeline."""

import json
import pytest
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

from src.ingestion.ingestion_pipeline import (
    DocumentValidator,
    CheckpointManager,
    IngestionPipeline,
)


class TestDocumentValidator:
    """Tests for DocumentValidator."""

    @pytest.fixture
    def validator(self):
        return DocumentValidator()

    def test_valid_document(self, validator):
        """Test a valid document passes validation."""
        doc = {
            'url': 'https://example.com/page',
            'title': 'Example Page Title',
            'content': 'A' * 200,
            'domain': 'example.com'
        }
        is_valid, error = validator.validate(doc)
        assert is_valid
        assert error == ""

    def test_missing_required_field(self, validator):
        """Test document missing a required field."""
        doc = {
            'url': 'https://example.com/page',
            'title': 'Example',
            'content': 'Content'
            # missing domain
        }
        is_valid, error = validator.validate(doc)
        assert not is_valid
        assert "Missing required field: domain" in error

    def test_invalid_url(self, validator):
        """Test document with invalid URL."""
        doc = {
            'url': 'not-a-url',
            'title': 'Example Page Title',
            'content': 'A' * 200,
            'domain': 'example.com'
        }
        is_valid, error = validator.validate(doc)
        assert not is_valid
        assert "Invalid URL" in error

    def test_title_too_short(self, validator):
        """Test document with too-short title."""
        doc = {
            'url': 'https://example.com/page',
            'title': 'Hi',
            'content': 'A' * 200,
            'domain': 'example.com'
        }
        is_valid, error = validator.validate(doc)
        assert not is_valid
        assert "Title too short" in error

    def test_content_too_short(self, validator):
        """Test document with too-short content."""
        doc = {
            'url': 'https://example.com/page',
            'title': 'Example Page Title',
            'content': 'Short',
            'domain': 'example.com'
        }
        is_valid, error = validator.validate(doc)
        assert not is_valid
        assert "Content too short" in error

    def test_domain_mismatch(self, validator):
        """Test document where domain doesn't match URL."""
        doc = {
            'url': 'https://example.com/page',
            'title': 'Example Page Title',
            'content': 'A' * 200,
            'domain': 'different.com'
        }
        is_valid, error = validator.validate(doc)
        assert not is_valid
        assert "Domain mismatch" in error

    def test_encoding_issues(self, validator):
        """Test document with encoding issues."""
        doc = {
            'url': 'https://example.com/page',
            'title': 'Valid Title',
            'content': 'Valid content ' * 50,
            'domain': 'example.com'
        }
        # This should pass since valid UTF-8
        is_valid, error = validator.validate(doc)
        assert is_valid


class TestCheckpointManager:
    """Tests for CheckpointManager."""

    @pytest.fixture
    def checkpoint_dir(self):
        """Create a temporary directory for checkpoints."""
        with tempfile.TemporaryDirectory() as tmpdir:
            yield tmpdir

    @pytest.fixture
    def manager(self, checkpoint_dir):
        return CheckpointManager(checkpoint_dir=checkpoint_dir)

    def test_save_and_load_checkpoint(self, manager):
        """Test saving and loading a checkpoint."""
        manager.save_checkpoint(
            job_id="test-job",
            current_file="segment-001.warc.gz",
            current_offset=500,
            indexed_count=450,
            metadata={"filtered": 50}
        )

        checkpoint = manager.load_checkpoint("test-job")
        assert checkpoint is not None
        assert checkpoint["job_id"] == "test-job"
        assert checkpoint["current_file"] == "segment-001.warc.gz"
        assert checkpoint["indexed_count"] == 450
        assert checkpoint["metadata"]["filtered"] == 50

    def test_load_nonexistent_checkpoint(self, manager):
        """Test loading a checkpoint that doesn't exist."""
        checkpoint = manager.load_checkpoint("nonexistent")
        assert checkpoint is None

    def test_delete_checkpoint(self, manager):
        """Test deleting a checkpoint."""
        manager.save_checkpoint(
            job_id="to-delete",
            current_file="file.gz",
            current_offset=0,
            indexed_count=0
        )

        checkpoint = manager.load_checkpoint("to-delete")
        assert checkpoint is not None

        manager.delete_checkpoint("to-delete")

        checkpoint = manager.load_checkpoint("to-delete")
        assert checkpoint is None

    def test_list_checkpoints(self, manager):
        """Test listing all checkpoints."""
        manager.save_checkpoint("job-1", "a.gz", 100, 90, {})
        manager.save_checkpoint("job-2", "b.gz", 200, 180, {})

        checkpoints = manager.list_checkpoints()
        assert len(checkpoints) == 2
        job_ids = {c["job_id"] for c in checkpoints}
        assert job_ids == {"job-1", "job-2"}


class TestIngestionPipeline:
    """Tests for IngestionPipeline."""

    @pytest.fixture
    def mock_vespa(self):
        return Mock()

    @pytest.fixture
    def pipeline(self, mock_vespa):
        return IngestionPipeline(
            vespa_client=mock_vespa,
            generate_embeddings=False
        )

    def test_process_valid_document(self, pipeline, mock_vespa):
        """Test processing a valid document."""
        mock_vespa.index_document.return_value = True

        docs = [{
            'url': 'https://example.com/page',
            'title': 'Example Page Title',
            'content': 'A' * 200,
            'domain': 'example.com'
        }]

        stats = pipeline.process_and_index(
            iter(docs),
            job_id="test-valid",
            resume_from_checkpoint=False
        )

        assert stats["indexed"] == 1
        assert stats["processed"] == 1

    def test_process_invalid_document(self, pipeline, mock_vespa):
        """Test processing an invalid document."""
        docs = [{
            'url': 'not-a-url',
            'title': 'Example',
            'content': 'Short',
            'domain': 'example.com'
        }]

        stats = pipeline.process_and_index(
            iter(docs),
            job_id="test-invalid",
            resume_from_checkpoint=False
        )

        assert stats["indexed"] == 0
        assert stats["filtered_validation"] == 1

    def test_process_with_domain_filter(self, mock_vespa):
        """Test processing with domain filtering."""
        from src.curation.domain_filter import DomainFilter, DomainFilterConfig

        config = DomainFilterConfig(
            whitelist=["stackoverflow.com"],
            blacklist=[]
        )
        domain_filter = DomainFilter(config)

        pipeline = IngestionPipeline(
            vespa_client=mock_vespa,
            domain_filter=domain_filter,
            generate_embeddings=False
        )

        mock_vespa.index_document.return_value = True

        docs = [
            {
                'url': 'https://stackoverflow.com/questions/123',
                'title': 'Stack Overflow Question',
                'content': 'A' * 200,
                'domain': 'stackoverflow.com'
            },
            {
                'url': 'https://spam.com/page',
                'title': 'Spam Page Title',
                'content': 'B' * 200,
                'domain': 'spam.com'
            },
        ]

        stats = pipeline.process_and_index(
            iter(docs),
            job_id="test-domain-filter",
            resume_from_checkpoint=False
        )

        assert stats["indexed"] == 1
        assert stats["filtered_domain"] == 1

    def test_process_with_pii_masking(self, mock_vespa):
        """Test processing with PII masking."""
        from src.curation.pii_detector import PIIConfig, DocumentPIIProcessor

        pii_config = PIIConfig(mask_emails=True)
        pii_processor = DocumentPIIProcessor(config=pii_config)

        pipeline = IngestionPipeline(
            vespa_client=mock_vespa,
            pii_processor=pii_processor,
            generate_embeddings=False
        )

        mock_vespa.index_document.return_value = True

        docs = [{
            'url': 'https://example.com/contact',
            'title': 'Contact Us Page Title',
            'content': 'Email us at test@example.com for info. ' + 'A' * 200,
            'domain': 'example.com'
        }]

        stats = pipeline.process_and_index(
            iter(docs),
            job_id="test-pii",
            resume_from_checkpoint=False
        )

        assert stats["indexed"] == 1
        assert stats["pii_masked"] >= 1

    def test_checkpoint_created(self, pipeline, mock_vespa):
        """Test that checkpoint is created after processing."""
        mock_vespa.index_document.return_value = True

        docs = [{
            'url': 'https://example.com/page',
            'title': 'Example Page Title',
            'content': 'A' * 200,
            'domain': 'example.com'
        }]

        pipeline.process_and_index(
            iter(docs),
            job_id="test-checkpoint",
            resume_from_checkpoint=False
        )

        checkpoint = pipeline.checkpoint_manager.load_checkpoint("test-checkpoint")
        assert checkpoint is not None
        assert checkpoint["indexed_count"] == 1
