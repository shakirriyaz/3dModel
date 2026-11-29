# AutoPlant team server. Build:  docker build -t autoplant .     Run:  docker run -p 8000:8000 -v autoplant-data:/data autoplant
FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 AUTOPLANT_DATA=/data AUTOPLANT_RUNS=/tmp HOST=0.0.0.0 PORT=8000
WORKDIR /app
COPY pyproject.toml README.md ./
COPY autoplant ./autoplant
COPY examples ./examples
RUN pip install . && useradd -m -u 10001 app && mkdir -p /data && chown app /data
USER app
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health')" || exit 1
CMD ["autoplant-server"]
