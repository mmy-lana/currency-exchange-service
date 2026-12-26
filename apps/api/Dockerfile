FROM python:alpine

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

COPY requirements.txt .

RUN pip install --no-cache-dir -r requirements.txt

COPY app/ ./app/

EXPOSE 8000

# --no-proxy-headers: keep the ASGI `client` address as the real socket peer.
# uvicorn's default proxy handling trusts X-Forwarded-For from 127.0.0.1, which
# would let a caller steer the rate-limit bucket (get_client_ip keys on the
# peer); the app's own TRUSTED_PROXIES policy is the single source of truth.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-proxy-headers"]
