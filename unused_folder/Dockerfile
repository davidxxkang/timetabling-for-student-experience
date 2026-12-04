# ==========================================
# Stage 1: Build Stage
# ==========================================
FROM python:3.11-slim AS builder

WORKDIR /build

COPY . .

# Ensure binary has execute permissions
RUN chmod +x src_khe/khe

# ==========================================
# Stage 2: Runtime Stage
# ==========================================
FROM python:3.11-slim AS runner

WORKDIR /app

# Install runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    libxml2 \
    && rm -rf /var/lib/apt/lists/*

# Copy ONLY the khe binary from builder to avoid overwriting /usr/local/bin
COPY --from=builder /build/src_khe/khe /usr/local/bin/khe
RUN chmod +x /usr/local/bin/khe

# Install Python packages
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy application source code
COPY . .

EXPOSE 8080

# ENTRYPOINT prevents Cloud Run or container wrappers from running standard python
ENTRYPOINT ["streamlit", "run", "app.py"]
CMD ["--server.port=8080", "--server.address=0.0.0.0"]