"""Tests that count tokens exactly need tiktoken, a checkout-only package.

Haejo itself never imports it: without a counter, paging uses an upper bound.
An install made with --no-dev skips these tests. CI has to run them, so there a
missing package stays an error."""
import importlib.util
import os
import unittest

needs_tiktoken = unittest.skipUnless(
    os.environ.get('CI') or importlib.util.find_spec('tiktoken'),
    'tiktoken is not installed (uv sync installs it with the dev group)')
