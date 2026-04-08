"""
PII Detection and Masking for Web Documents

Detects and masks Personally Identifiable Information in web content.
"""

import re
import logging
from typing import Optional
from dataclasses import dataclass
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)


@dataclass
class PIIConfig:
    """Configuration for PII detection."""
    mask_emails: bool = True
    mask_phones: bool = True
    mask_ssn: bool = True
    mask_credit_cards: bool = True
    mask_ips: bool = True
    mask_dates: bool = False  # Often too aggressive
    mask_names: bool = False  # Requires NER model
    replacement: str = "[REDACTED]"
    min_confidence: float = 0.8


@dataclass
class PIIFinding:
    """A detected PII instance."""
    type: str
    value: str
    start: int
    end: int
    confidence: float
    masked_value: str


class PIIDetector:
    """
    Detect and mask PII in text using regex patterns.

    For more accurate name detection, uses Presidio if available.

    Usage:
        detector = PIIDetector()
        findings = detector.detect("Contact john@example.com or 555-123-4567")
        print(findings)

        masked = detector.mask("Contact john@example.com")
        print(masked)  # "Contact [REDACTED]"
    """

    # Regex patterns for different PII types
    PATTERNS = {
        'email': re.compile(
            r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b',
            re.IGNORECASE
        ),
        'phone_us': re.compile(
            r'\b(?:\+?1[-.\s]?)?(?:\(?[0-9]{3}\)?[-.\s]?)?[0-9]{3}[-.\s]?[0-9]{4}\b'
        ),
        'phone_intl': re.compile(
            r'\b\+?[0-9]{1,3}[-.\s]?(?:\([0-9]{1,4}\)|[0-9]{1,4})[-.\s]?[0-9]{1,4}[-.\s]?[0-9]{1,9}\b'
        ),
        'ssn': re.compile(
            r'\b[0-9]{3}-[0-9]{2}-[0-9]{4}\b'
        ),
        'credit_card': re.compile(
            r'\b(?:[0-9]{4}[-\s]?){3}[0-9]{4}\b'
        ),
        'ip_v4': re.compile(
            r'\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b'
        ),
        'ip_v6': re.compile(
            r'\b(?:[0-9a-fA-F]{1,4}:){7}[0-9a-fA-F]{1,4}\b'
        ),
        'date_iso': re.compile(
            r'\b[0-9]{4}-[0-9]{2}-[0-9]{2}\b'
        ),
        'date_us': re.compile(
            r'\b[0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4}\b'
        )
    }

    def __init__(self, config: Optional[PIIConfig] = None):
        """
        Initialize PII detector.

        Args:
            config: Detection configuration
        """
        self.config = config or PIIConfig()
        self._presidio_analyzer = None
        self._presidio_anonymizer = None

    def _load_presidio(self):
        """Lazy load Presidio for better NER."""
        if self._presidio_analyzer is None:
            try:
                from presidio_analyzer import AnalyzerEngine
                from presidio_anonymizer import AnonymizerEngine

                self._presidio_analyzer = AnalyzerEngine()
                self._presidio_anonymizer = AnonymizerEngine()
                logger.info("Loaded Presidio for enhanced PII detection")
            except ImportError:
                logger.debug("Presidio not available, using regex only")

        return self._presidio_analyzer is not None

    def detect_regex(self, text: str) -> list[PIIFinding]:
        """Detect PII using regex patterns."""
        findings = []

        # Email
        if self.config.mask_emails:
            for match in self.PATTERNS['email'].finditer(text):
                findings.append(PIIFinding(
                    type='email',
                    value=match.group(),
                    start=match.start(),
                    end=match.end(),
                    confidence=0.95,
                    masked_value=self.config.replacement
                ))

        # Phone numbers
        if self.config.mask_phones:
            for pattern_name in ['phone_us', 'phone_intl']:
                for match in self.PATTERNS[pattern_name].finditer(text):
                    # Skip if it's part of an already found email
                    overlaps = any(
                        f.start <= match.start() < f.end or
                        f.start < match.end() <= f.end
                        for f in findings
                    )
                    if not overlaps:
                        findings.append(PIIFinding(
                            type='phone',
                            value=match.group(),
                            start=match.start(),
                            end=match.end(),
                            confidence=0.8,
                            masked_value=self.config.replacement
                        ))

        # SSN
        if self.config.mask_ssn:
            for match in self.PATTERNS['ssn'].finditer(text):
                findings.append(PIIFinding(
                    type='ssn',
                    value=match.group(),
                    start=match.start(),
                    end=match.end(),
                    confidence=0.95,
                    masked_value=self.config.replacement
                ))

        # Credit cards
        if self.config.mask_credit_cards:
            for match in self.PATTERNS['credit_card'].finditer(text):
                # Validate using Luhn algorithm
                if self._luhn_check(match.group()):
                    findings.append(PIIFinding(
                        type='credit_card',
                        value=match.group(),
                        start=match.start(),
                        end=match.end(),
                        confidence=0.9,
                        masked_value=self.config.replacement
                    ))

        # IP addresses
        if self.config.mask_ips:
            for pattern_name in ['ip_v4', 'ip_v6']:
                for match in self.PATTERNS[pattern_name].finditer(text):
                    findings.append(PIIFinding(
                        type='ip_address',
                        value=match.group(),
                        start=match.start(),
                        end=match.end(),
                        confidence=0.7,  # IPs may be intentional in tech docs
                        masked_value=self.config.replacement
                    ))

        return findings

    def detect_presidio(self, text: str) -> list[PIIFinding]:
        """Detect PII using Presidio (if available)."""
        if not self._load_presidio():
            return []

        findings = []

        results = self._presidio_analyzer.analyze(
            text=text,
            language='en'
        )

        for result in results:
            if result.score >= self.config.min_confidence:
                # Map Presidio entity types
                entity_type = result.entity_type.lower()
                if entity_type in ['email_address'] and not self.config.mask_emails:
                    continue
                if entity_type in ['phone_number'] and not self.config.mask_phones:
                    continue
                if entity_type in ['us_ssn'] and not self.config.mask_ssn:
                    continue
                if entity_type in ['credit_card'] and not self.config.mask_credit_cards:
                    continue
                if entity_type in ['person'] and not self.config.mask_names:
                    continue

                findings.append(PIIFinding(
                    type=entity_type,
                    value=text[result.start:result.end],
                    start=result.start,
                    end=result.end,
                    confidence=result.score,
                    masked_value=self.config.replacement
                ))

        return findings

    def detect(self, text: str) -> list[PIIFinding]:
        """
        Detect all PII in text.

        Args:
            text: Input text

        Returns:
            List of PIIFinding objects
        """
        # Start with regex detection
        findings = self.detect_regex(text)

        # Add Presidio findings if available
        if self.config.mask_names:
            presidio_findings = self.detect_presidio(text)
            # Merge, avoiding duplicates
            for pf in presidio_findings:
                overlaps = any(
                    f.start <= pf.start < f.end or
                    f.start < pf.end <= f.end
                    for f in findings
                )
                if not overlaps:
                    findings.append(pf)

        # Sort by position
        findings.sort(key=lambda f: f.start)

        return findings

    def mask(self, text: str) -> str:
        """
        Mask all PII in text.

        Args:
            text: Input text

        Returns:
            Text with PII replaced by [REDACTED]
        """
        findings = self.detect(text)

        if not findings:
            return text

        # Build masked text
        result = []
        last_end = 0

        for finding in findings:
            result.append(text[last_end:finding.start])
            result.append(finding.masked_value)
            last_end = finding.end

        result.append(text[last_end:])

        return ''.join(result)

    def _luhn_check(self, card_number: str) -> bool:
        """Validate credit card number using Luhn algorithm."""
        digits = [int(d) for d in card_number if d.isdigit()]
        if len(digits) < 13 or len(digits) > 19:
            return False

        checksum = 0
        reverse_digits = digits[::-1]

        for i, digit in enumerate(reverse_digits):
            if i % 2 == 1:
                digit *= 2
                if digit > 9:
                    digit -= 9
            checksum += digit

        return checksum % 10 == 0


class DocumentPIIProcessor:
    """
    Process documents to detect and mask PII.

    Usage:
        processor = DocumentPIIProcessor()
        clean_doc = processor.process(document)
    """

    def __init__(
        self,
        config: Optional[PIIConfig] = None,
        fields_to_check: Optional[list[str]] = None
    ):
        """
        Initialize document processor.

        Args:
            config: PII detection config
            fields_to_check: Document fields to check (default: title, content)
        """
        self.detector = PIIDetector(config)
        self.fields_to_check = fields_to_check or ['title', 'content']

    def process(self, document: dict) -> dict:
        """
        Process a document, masking PII in specified fields.

        Args:
            document: Document dict

        Returns:
            Document dict with PII masked
        """
        result = document.copy()

        for field in self.fields_to_check:
            if field in result and isinstance(result[field], str):
                original = result[field]
                masked = self.detector.mask(original)

                if masked != original:
                    result[field] = masked
                    result[f'{field}_pii_masked'] = True

        return result

    def analyze(self, document: dict) -> dict:
        """
        Analyze a document for PII without masking.

        Args:
            document: Document dict

        Returns:
            Analysis results with PII counts
        """
        results = {
            'total_findings': 0,
            'by_type': {},
            'by_field': {}
        }

        for field in self.fields_to_check:
            if field in document and isinstance(document[field], str):
                findings = self.detector.detect(document[field])

                results['by_field'][field] = len(findings)
                results['total_findings'] += len(findings)

                for finding in findings:
                    results['by_type'][finding.type] = results['by_type'].get(finding.type, 0) + 1

        return results


def main():
    """CLI entry point for PII detection."""
    import argparse
    import json

    parser = argparse.ArgumentParser(description="Detect and mask PII")
    parser.add_argument(
        "--input",
        help="Input JSONL file with documents"
    )
    parser.add_argument(
        "--output",
        help="Output JSONL file with masked documents"
    )
    parser.add_argument(
        "--text",
        help="Single text to analyze"
    )
    parser.add_argument(
        "--analyze-only",
        action="store_true",
        help="Only analyze, don't mask"
    )
    parser.add_argument(
        "--replacement",
        default="[REDACTED]",
        help="Replacement string for PII"
    )

    args = parser.parse_args()

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s"
    )

    config = PIIConfig(replacement=args.replacement)
    detector = PIIDetector(config)

    # Single text test
    if args.text:
        findings = detector.detect(args.text)
        print(f"\nFound {len(findings)} PII instances:")
        for f in findings:
            print(f"  {f.type}: '{f.value}' at {f.start}-{f.end} (confidence: {f.confidence:.2f})")

        if not args.analyze_only:
            masked = detector.mask(args.text)
            print(f"\nMasked text:\n{masked}")
        return

    # Batch processing
    if args.input:
        processor = DocumentPIIProcessor(config)

        with open(args.input, 'r') as f:
            documents = [json.loads(line) for line in f if line.strip()]

        if args.analyze_only:
            total_findings = 0
            for doc in documents:
                analysis = processor.analyze(doc)
                total_findings += analysis['total_findings']

            print(f"Analyzed {len(documents)} documents")
            print(f"Total PII findings: {total_findings}")
        else:
            output_path = args.output or args.input.replace('.jsonl', '.masked.jsonl')

            with open(output_path, 'w') as f:
                for doc in documents:
                    clean_doc = processor.process(doc)
                    f.write(json.dumps(clean_doc) + '\n')

            print(f"Processed {len(documents)} documents")
            print(f"Output: {output_path}")


if __name__ == "__main__":
    main()