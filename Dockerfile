# Build the frontend with Node; run the app in a smaller Python image.
FROM node:24-bookworm-slim AS web-build
WORKDIR /build/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TWIGGY_ENV=production TWIGGY_RATE_LIMITS=on
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ ./app/
COPY data/twiggy_genie_v1.zip ./data/twiggy_genie_v1.zip
COPY --from=web-build /build/web/dist ./web/dist
RUN useradd --create-home --uid 10001 twiggy
USER twiggy
EXPOSE 10000
CMD ["python", "-m", "app.serve"]
