FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 \
    FAIRPLACE_ENV=production FAIRPLACE_DATA_DIR=/var/lib/fairplace PORT=8080
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/* \
    && groupadd --gid 10001 fairplace \
    && useradd --uid 10001 --gid fairplace --no-create-home fairplace \
    && mkdir -p /var/lib/fairplace && chown fairplace:fairplace /var/lib/fairplace
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY *.py ./
COPY static/ ./static/
COPY data/inventory/ ./data/inventory/
COPY data/studies/dearborn/results/ ./data/studies/dearborn/results/
USER fairplace
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,os; h=os.environ['FAIRPLACE_ALLOWED_HOSTS'].split(',')[0].strip(); r=urllib.request.Request('http://127.0.0.1:'+os.environ.get('PORT','8080')+'/api/health',headers={'Host':h}); urllib.request.urlopen(r,timeout=4)"
CMD ["python", "serve.py"]
