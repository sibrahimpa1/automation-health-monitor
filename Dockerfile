FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi<0.130" "uvicorn<0.40" "anthropic>=1,<2"
COPY tripwire ./tripwire
ENV TRIPWIRE_SERVICE=1 TRIPWIRE_DB=/app/var/tripwire.db
RUN useradd --uid 10001 --no-create-home tripwire && mkdir -p /app/var && chown tripwire /app/var
USER tripwire
VOLUME /app/var
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/readyz', timeout=2)"]
CMD ["uvicorn", "tripwire.api:app", "--host", "0.0.0.0", "--port", "8000"]
