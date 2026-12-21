FROM python:3.12-slim
WORKDIR /app
RUN pip install --no-cache-dir "fastapi<0.130" "uvicorn<0.40" "anthropic>=1,<2"
COPY tripwire ./tripwire
ENV TRIPWIRE_SERVICE=1 TRIPWIRE_DB=/app/var/tripwire.db
RUN mkdir -p /app/var
EXPOSE 8000
CMD ["uvicorn", "tripwire.api:app", "--host", "0.0.0.0", "--port", "8000"]
