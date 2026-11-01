# The headless browser the chat's browse tool drives: Playwright's own image
# with Chromium, plus the script that runs one page visit from a JSON spec
# on stdin. Run with a network (pages must load) but every request the page
# makes is checked against private, loopback and link-local addresses.
FROM mcr.microsoft.com/playwright/python:v1.64.1-noble
# the image carries the browsers but, from 1.64, not the Python package
RUN pip install --no-cache-dir --break-system-packages playwright==1.64.1 2>/dev/null || \
    pip install --no-cache-dir playwright==1.64.1
COPY browse.py /opt/browse.py
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /tmp
