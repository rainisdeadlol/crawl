"""Install the one process-wide warning filter crawl needs.

trafilatura and requests import urllib3's SOCKS helper at import time, which
warns about the missing optional PySocks on every process start. crawl never
uses SOCKS proxies. Imported first from ``crawl/__init__`` so the filter is in
place before those imports run.
"""
import warnings

warnings.filterwarnings("ignore", message="SOCKS support in urllib3")
