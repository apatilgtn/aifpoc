# Build from the services/ folder:  docker build -f tools_service/Dockerfile -t tools-service .
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml .
RUN pip install --no-cache-dir "fastapi>=0.115" "uvicorn[standard]>=0.30" "pydantic>=2.7" "PyJWT[crypto]>=2.9" \
    "azure-identity>=1.17" "azure-mgmt-resourcegraph>=8.0" "azure-mgmt-monitor>=6.0" \
    "azure-mgmt-alertsmanagement>=1.0" "azure-mgmt-resourcehealth>=1.0.0b5" "azure-mgmt-costmanagement>=4.0" \
    "azure-keyvault-secrets>=4.8" "httpx>=0.27"
COPY guardrails ./guardrails
COPY shared ./shared
COPY tools_service ./tools_service
RUN useradd --uid 10001 --no-create-home app
USER 10001
EXPOSE 8080
CMD ["uvicorn", "tools_service.main:app", "--host", "0.0.0.0", "--port", "8080"]
