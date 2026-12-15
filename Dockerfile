FROM node:24-bookworm-slim AS ui
WORKDIR /app/frontend
ENV NEXT_TELEMETRY_DISABLED=1
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build && npm prune --omit=dev

FROM python:3.12-slim-bookworm

WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src

RUN apt-get update && apt-get install -y --no-install-recommends libstdc++6 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
COPY --from=ui /usr/local/bin/node /usr/local/bin/node
COPY --from=ui /app/frontend/node_modules ./frontend/node_modules
COPY --from=ui /app/frontend/.next ./frontend/.next
RUN mkdir -p /app/data/workbench

CMD ["uvicorn", "workbench.web:app", "--host", "0.0.0.0", "--port", "8000"]
