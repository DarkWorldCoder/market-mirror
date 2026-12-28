"""Offline coverage for normalization of uploaded seed text."""
import unittest

from app.services.text_processor import TextProcessor


class TextProcessorTests(unittest.TestCase):
    def test_line_endings(self):
        self.assertEqual(TextProcessor.preprocess_text("one\r\ntwo\rthree\nfour"),
                         "one\ntwo\nthree\nfour")

    def test_blank_line_runs_preserve_a_paragraph_break(self):
        self.assertEqual(TextProcessor.preprocess_text("one\n\n\n\n\ntwo"), "one\n\ntwo")

    def test_trims_each_line_and_outer_whitespace(self):
        self.assertEqual(TextProcessor.preprocess_text("\n  hello  world \t\n\t next \n\n"),
                         "hello  world\nnext")
        self.assertEqual(TextProcessor.preprocess_text(" \t\r\n "), "")

    def test_empty_statistics(self):
        self.assertEqual(TextProcessor.get_text_stats(""),
                         {"total_chars": 0, "total_lines": 1, "total_words": 0})

    def test_unicode_statistics_count_codepoints_and_whitespace_tokens(self):
        # Word count is whitespace-token based, not a CJK word segmenter.
        text = "你好 世界\n日本語"
        self.assertEqual(TextProcessor.get_text_stats(text),
                         {"total_chars": 9, "total_lines": 2, "total_words": 3})
